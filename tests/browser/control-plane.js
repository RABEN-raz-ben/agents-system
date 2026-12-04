async page => {
  const shell=(BROWSER_SHELL)(page);
  page.setDefaultTimeout(15000);
  const check=(condition,message)=>{ if (!condition) throw new Error(message); };
  const origin=new URL("/",page.url()).href;
  const url=path=>new URL("/api/"+path,origin).href;
  const headers=token=>({Authorization:"Bearer "+token});
  const button=name=>page.getByRole("button",{name,exact:true});
  const heading=name=>page.getByRole("heading",{name,exact:true});
  const project="ui-shared-"+FIXTURE_SUFFIX;
  const privateProject="ui-private-"+FIXTURE_SUFFIX;
  const browserUser="ui-web-"+FIXTURE_SUFFIX;
  const workstation="ui-workstation-"+FIXTURE_SUFFIX;
  const laptop="ui-laptop-"+FIXTURE_SUFFIX;
  const model=(name,digest)=>({name,provider:"local",digest:"sha256:"+digest.repeat(64),context_tokens:8192});
  const expected=model("workstation-model","a");
  const smaller=model("laptop-model","b");
  const fixtureAnswer="Synthetic worker API result <script>hello()</script>";
  let localRequests=0;
  page.on("request",request=>{ if (new URL(request.url()).pathname==="/api/agents") localRequests++; });

  async function signIn(token,language="en") {
    await page.getByLabel(language==="en" ? "Access key" : "מפתח גישה",{exact:true}).fill(token);
    await button(language==="en" ? "Open workbench" : "כניסה לסביבת העבודה").click();
    await heading(language==="en" ? "Shared Relay" : "Relay משותפת").waitFor();
  }

  async function workerRequest(worker,action,data) {
    const response=await page.request.post(url("cluster/worker/"+action),{
      headers:{...headers(worker.token),"X-Relay-Worker":worker.id},data,
    });
    check(response.ok(),"Worker "+action+" returned "+response.status());
    return response.json();
  }

  check((await page.request.get(url("session"))).status()===401,"Anonymous session was accepted");
  await page.evaluate(()=>localStorage.setItem("relay-language","en"));
  await page.reload();
  await signIn(FIXTURE_ADMIN_KEY);
  await shell.navigate("Compute cluster");
  await shell.details(/^Create shared project$/);
  await page.getByLabel("Project identifier",{exact:true}).fill(project);
  await page.locator("form").getByRole("button",{name:"Create shared project",exact:true}).click();
  await page.waitForFunction(id=>document.querySelector(".top .project input")?.value===id,project);
  await heading("Shared evaluation and knowledge").locator("..").getByText(project,{exact:true}).waitFor();

  const admin={headers:headers(FIXTURE_ADMIN_KEY)};
  const learning=heading("Continuous learning").locator("..");
  const learningUrl=url("cluster/projects/"+project+"/learning");
  const learningButton=name=>learning.getByRole("button",{name,exact:true});
  const sessionButton=action=>learning.locator(`[data-learning-action="session-${action}"]`);
  const learningState=async()=>{
    const response=await page.request.get(learningUrl,admin);
    check(response.ok(),"Learning state request failed");
    return response.json();
  };
  await learning.getByText("No experiment decisions yet.",{exact:true}).waitFor();

  const enrolled=await page.request.post(url("cluster/workers"),{
    ...admin,data:{worker_id:"ui-learning-"+FIXTURE_SUFFIX,projects:[project],kinds:["learning"]},
  });
  check(enrolled.ok(),"Learning worker could not be enrolled");
  const learner=await enrolled.json();
  const learningHeartbeat=idle=>workerRequest(learner,"heartbeat",{
    hardware:{cpu_cores:8,ram_mib:16384,vram_mib:0,os:"synthetic",arch:"arm64",
      learning:{profile:"balanced",ready:true,reason:null,max_tokens:12000,max_seconds:60,
        session_protocol:2,idle_ready:idle,idle_reason:idle ? null : "user_active",requires_idle:true}},
    models:[{...expected,learning_weight_mib:4096}],revision:"a".repeat(40),
  });
  await learningHeartbeat(false);
  await shell.navigate("Shared Relay");
  await page.getByRole("combobox",{name:"Shared project",exact:true}).selectOption(project);
  const quick=page.locator(".learning-quick");
  check(!await page.getByLabel("Task instructions",{exact:true}).isVisible(),
    "The task form crowds the learning start screen");
  await quick.getByRole("radio",{name:/^Balanced/}).waitFor();
  check(await quick.getByRole("radio").count()===3 && await quick.getByRole("radio",{name:/^Balanced/}).isChecked(),
    "Quick learning does not show its three levels with Balanced selected");
  await quick.getByRole("radio",{name:/^Eco/}).check();
  check(await quick.getByRole("radio",{name:/^Eco/}).isChecked(),"The learning level cannot be changed");
  await quick.getByRole("radio",{name:/^Balanced/}).check();
  check(!await quick.getByLabel("Active learning time",{exact:true}).isVisible(),
    "Quick start showed advanced fields before the user opened them");
  const startRequest=page.waitForRequest(request=>request.method()==="POST" && request.url()===learningUrl+"/sessions");
  await quick.getByRole("button",{name:"Start learning",exact:true}).click();
  await quick.locator('[data-learning-action="session-pause"]').waitFor();
  const start=(await startRequest).postDataJSON();
  check(start.duration_seconds===900 && start.profile==="balanced" && start.idle_only===true
    && start.auto_resume===true && start.worker==null,"The learning form did not submit its safe defaults");
  const started=(await learningState()).sessions[0];
  check(started.state==="waiting" && started.reason==="user_active" && started.remaining_seconds===900,
    "User activity did not keep the full session budget waiting");
  check((await workerRequest(learner,"claim",{})).task===null,"An active-user Worker received learning work");

  await page.goto("about:blank");
  await learningHeartbeat(true);
  await workerRequest(learner,"claim",{});
  const {task:study}=await workerRequest(learner,"claim",{});
  check(study?.kind==="learning" && study.max_tokens===6000 && study.timeout_seconds===35,
    "An idle Worker did not claim bounded screening work without the workbench open");
  const [firstCase]=study.payload.cases;
  await workerRequest(learner,"finish",{
    task_id:study.id,lease_token:study.lease_token,success:true,
    result:{protocol:1,experiment_id:study.payload.experiment_id,cohort_digest:study.payload.cohort_digest,
      model_digest:expected.digest,cases:[{id:firstCase.id,answer:"{}",status:"answered",tokens:100,
        calls:1,elapsed_ms:20,mode:"dynamic"}]},
  });
  const worked=(await learningState()).sessions[0];
  check(worked.id===started.id && worked.completed===1 && worked.active_ms>0 && worked.remaining_seconds<900,
    "The learning receipt and active time were not persisted while the workbench was closed: "+
    JSON.stringify({completed:worked.completed,active:worked.active_seconds,remaining:worked.remaining_seconds}));
  await page.goto(origin);
  await signIn(FIXTURE_ADMIN_KEY);
  await page.getByRole("combobox",{name:"Shared project",exact:true}).selectOption(project);
  await quick.getByText("Checks completed",{exact:true}).waitFor();
  check(await quick.getByText("Checks completed",{exact:true}).locator("xpath=following-sibling::dd[1]").textContent()==="1",
    "The shared home did not display the saved learning result");
  await shell.navigate("Compute cluster");
  await shell.project(project);
  await sessionButton("pause").click();
  await sessionButton("resume").waitFor();
  const manuallyPaused=(await learningState()).sessions[0];
  check(manuallyPaused.state==="paused" && manuallyPaused.remaining_seconds===worked.remaining_seconds,
    "Manual pause changed the remaining session budget");
  check((await workerRequest(learner,"claim",{})).task===null,"A manual pause allowed another claim");
  await sessionButton("resume").click();
  await sessionButton("pause").waitFor();
  check((await learningState()).sessions[0].id===started.id,"Resume started a new session");
  await sessionButton("stop").click();
  await sessionButton("start").waitFor();
  check((await learningState()).sessions[0].state==="stopped","Stop did not finalize the session");
  check((await workerRequest(learner,"claim",{})).task===null,"Stopped session resumed background work");

  await learningButton("Enable automatic selection").click();
  await learningButton("Require review").waitFor();
  check((await (await page.request.get(learningUrl,admin)).json()).policy.auto_promote===true,
    "The coordinator did not persist automatic research selection");
  await learningButton("Require review").click();
  await learningButton("Enable automatic selection").waitFor();
  const paused=await learningState();
  check(paused.sessions[0].state==="stopped" && paused.policy.auto_promote===false,
    "The learning session did not remain stopped and require review");
  await page.route(learningUrl,route=>route.fulfill({status:503,json:{detail:"fixture outage"}}),{times:1});
  await button("Refresh").click();
  await learning.getByText("Learning status could not be loaded.",{exact:true}).waitFor();
  check(await sessionButton("start").count()===0,"An unavailable policy retained live controls");
  await button("Refresh").click();
  await sessionButton("start").waitFor();

  // A transport fixture exercises the visual projection only. The control
  // plane test does not manufacture evaluated outcomes in PostgreSQL.
  const comparison={paired:8,baseline_passed:5,candidate_passed:7,gains:2,regressions:0,
    baseline_tokens:850,candidate_tokens:1240,baseline_ms:510,candidate_ms:820};
  const reviewable={id:"a".repeat(32),state:"reviewable",hypothesis:"Synthetic paired outcome",
    area:"planning",model:"fixture-local",revision:"a".repeat(40),baseline:{mode:"direct"},candidate:{mode:"dynamic"},
    evidence:"coordinator_graded_worker",
    updated_at:"2026-01-01T08:00:00Z",metrics:{fresh:comparison},
    phases:[{stage:"fresh",arm:"candidate",status:"succeeded",completed:2,total:2}]};
  const rejected={...reviewable,id:"b".repeat(32),state:"rejected",hypothesis:"Synthetic regression",
    reason:"regression",updated_at:"2025-12-31T08:00:00Z",
    metrics:{fresh:{...comparison,candidate_passed:4,gains:0,regressions:1}}};
  const inFlight={...reviewable,id:"c".repeat(32),state:"running",hypothesis:"Synthetic active experiment",metrics:null};
  const lightWorker={id:"ui-light-fixture",online:true,eligible:false,hardware:{learning:{profile:"light",ready:true,
    max_tokens:6000,max_seconds:35}}};
  const projection={...paused,policy:{...paused.policy},experiments:[inFlight,reviewable,rejected],workers:[lightWorker]};
  await page.route(learningUrl,route=>route.fulfill({json:projection}));
  let promotedBody;
  await page.route(learningUrl+"/promote",route=>{
    promotedBody=route.request().postDataJSON();
    projection.champion={experiment_id:reviewable.id,variant:reviewable.candidate,model:reviewable.model,revision:reviewable.revision};
    projection.policy.generation++;
    return route.fulfill({json:{}});
  });
  let rollbackBody;
  await page.route(learningUrl+"/rollback",route=>{
    rollbackBody=route.request().postDataJSON();
    projection.champion=null;
    projection.policy.generation++;
    return route.fulfill({json:{}});
  });
  let retirementBody;
  await page.route(learningUrl+"/retire",route=>{
    retirementBody=route.request().postDataJSON();
    projection.experiments[0]={...inFlight,state:"failed",reason:"operator_retired"};
    projection.policy.generation++;
    return route.fulfill({json:{}});
  });
  await button("Refresh").click();
  const chart=learning.locator("figure").filter({hasText:"Recent paired results on fresh cases"});
  await chart.getByText("4 / 8",{exact:true}).waitFor();
  const ratio=await chart.locator(".learning-score-fill.baseline").first().evaluate(fill =>
    fill.getBoundingClientRect().width / fill.parentElement.getBoundingClientRect().width);
  check(ratio>0.61 && ratio<0.64,"Hosted CSP blocked the proportional learning chart");
  const lightweight=learning.locator(`[data-learning-worker="${lightWorker.id}"]`);
  await lightweight.locator(":scope > summary").click();
  await lightweight.getByText("Ready",{exact:true}).waitFor();
  await lightweight.getByText("Requirements unmet",{exact:true}).waitFor();
  const experiment=learning.locator(`[data-experiment="${reviewable.id}"]`);
  await experiment.getByText(reviewable.hypothesis,{exact:true}).click();
  await experiment.getByText("5 / 8",{exact:true}).waitFor();
  await experiment.getByText("7 / 8",{exact:true}).waitFor();
  await experiment.getByText("Worker responses graded by the coordinator",{exact:true}).waitFor();
  const regression=learning.locator(`[data-experiment="${rejected.id}"]`);
  await regression.getByText(rejected.hypothesis,{exact:true}).click();
  await regression.getByText("Regression detected",{exact:true}).waitFor();
  check(await regression.getByRole("button",{name:"Select for research",exact:true}).count()===0,
    "The dashboard offered research selection for a rejected candidate");
  const confirm=experiment.getByLabel("Use this candidate in subsequent research experiments.",{exact:true});
  await experiment.getByRole("button",{name:"Select for research",exact:true}).click();
  check(promotedBody===undefined && await confirm.evaluate(node=>!node.validity.valid),"Selection bypassed explicit confirmation");
  await confirm.check();
  await experiment.getByRole("button",{name:"Select for research",exact:true}).click();
  await learning.getByText("Learning state updated.",{exact:true}).waitFor();
  check(promotedBody?.generation===paused.policy.generation && promotedBody.experiment_id===reviewable.id,
    "Research selection did not identify the experiment and current policy generation");
  await learning.getByText("Research rollback",{exact:true}).click();
  await learning.getByLabel("Restore the previous research selection.",{exact:true}).check();
  await learningButton("Restore prior research selection").click();
  await learning.getByText("Research rollback",{exact:true}).waitFor({state:"detached"});
  check(rollbackBody?.generation===paused.policy.generation+1,"Rollback omitted the current policy generation");

  const activeExperiment=learning.locator(`[data-experiment="${inFlight.id}"]`);
  await activeExperiment.getByText(inFlight.hypothesis,{exact:true}).click();
  await activeExperiment.getByText("Close this experiment",{exact:true}).click();
  await activeExperiment.getByLabel("End this experiment and continue with other hypotheses.",{exact:true}).check();
  await activeExperiment.getByRole("button",{name:"Retire experiment",exact:true}).click();
  await activeExperiment.getByText("Retired",{exact:true}).waitFor();
  check(retirementBody?.generation===paused.policy.generation+2 && retirementBody.experiment_id===inFlight.id,
    "Retirement omitted the active experiment or current policy generation");
  await page.unroute(learningUrl);
  await page.unroute(learningUrl+"/promote");
  await page.unroute(learningUrl+"/rollback");
  await page.unroute(learningUrl+"/retire");
  await shell.account("עברית");
  await page.setViewportSize({width:390,height:844});
  await page.emulateMedia({colorScheme:"dark"});
  await page.waitForFunction(()=>document.documentElement.dataset.theme==="dark");
  const learningHebrew=heading("למידה רציפה").locator("..");
  await learningHebrew.locator('[data-learning-action="session-start"]').waitFor();
  check(await learningHebrew.evaluate(node=>getComputedStyle(node).backgroundColor)==="rgb(18, 33, 61)",
    "The learning dashboard did not use the RABEN dark surface");
  check(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "The learning dashboard overflows Hebrew mobile width");
  await page.emulateMedia({colorScheme:"light"});
  await page.waitForFunction(()=>document.documentElement.dataset.theme==="light");
  check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),
    "The light learning dashboard overflows Hebrew mobile width");
  await shell.navigate("Relay משותפת");
  await page.getByRole("combobox",{name:"פרויקט משותף",exact:true}).selectOption(project);
  await quick.getByRole("button",{name:"התחלת למידה",exact:true}).waitFor();
  check(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),
    "Quick learning overflows Hebrew mobile width");
  await page.emulateMedia({colorScheme:"dark"});
  await page.waitForFunction(()=>document.documentElement.dataset.theme==="dark");
  check(await quick.evaluate(node=>getComputedStyle(node).backgroundColor)==="rgb(18, 33, 61)",
    "Quick learning did not use the dark surface");
  await page.emulateMedia({colorScheme:"light"});
  await page.waitForFunction(()=>document.documentElement.dataset.theme==="light");
  if (FIXTURE_LEARNING_SCREENSHOT) {
    await quick.screenshot({path:FIXTURE_LEARNING_SCREENSHOT,animations:"disabled"});
  }
  await shell.account("English");
  await heading("Continuous learning").waitFor();
  check(await page.evaluate(()=>document.documentElement.dir==="ltr" && document.documentElement.scrollWidth<=innerWidth),
    "The learning dashboard overflows English mobile width");
  await page.setViewportSize({width:1280,height:720});
  await shell.navigate("Compute cluster");

  const createPrivate=await page.request.put(url("cluster/projects/"+privateProject),admin);
  check(createPrivate.ok(),"Private test project could not be registered ("+createPrivate.status()+")");
  const workerSetup=async worker_id=>{
    const response=await page.request.post(url("cluster/workers"),{
      ...admin,data:{worker_id,projects:[project],kinds:["prompt"]},
    });
    check(response.ok(),"Fixture worker could not be enrolled");
    return response.json();
  };
  const primary=await workerSetup(workstation);
  const alternate=await workerSetup(laptop);

  const accounts=heading("Browser users and permissions").locator("..");
  await shell.details(/^Create browser user$/,accounts);
  await accounts.getByLabel("Browser user identifier",{exact:true}).fill(browserUser);
  await accounts.getByLabel("Submit tasks",{exact:true}).check();
  await accounts.getByRole("button",{name:"Create browser user",exact:true}).click();
  const keyInput=accounts.getByLabel("Browser sign-in key",{exact:true});
  await keyInput.waitFor();
  check(await keyInput.getAttribute("type")==="password","Browser key was rendered in the clear");
  const browserToken=await keyInput.inputValue();
  await accounts.getByRole("button",{name:"Hide key",exact:true}).click();
  check(await keyInput.count()===0,"Hidden browser key remained mounted");
  await shell.account("Sign out");
  await page.route("**/api/cluster/member/state",route=>route.fulfill({
    status:503,contentType:"application/json",body:JSON.stringify({detail:"Temporary coordinator outage"}),
  }),{times:1});
  await signIn(browserToken);
  await heading("Task queue and results").waitFor();
  const options=await page.getByRole("combobox",{name:"Shared project",exact:true}).locator("option").allTextContents();
  check(options.length===1 && options[0]===project,"The browser saw an ungranted project");
  check((await page.request.get(url("cluster/member/projects/"+privateProject+"/knowledge"),{
    headers:headers(browserToken),
  })).status()===403,"Direct browser-key requests crossed project grants");
  check([401,403].includes((await page.request.get(url("cluster/overview"),{headers:headers(browserToken)})).status()),
    "Browser key could access administrator overview");
  check([401,403].includes((await page.request.get(learningUrl,{headers:headers(browserToken)})).status()),
    "Browser key could read the learning control panel");
  check([401,403].includes((await page.request.patch(learningUrl,{headers:headers(browserToken),
    data:{enabled:true,generation:paused.policy.generation}})).status()),"Browser key could change the learning policy");
  await page.locator(".top .tool-launch").click();
  check(await page.locator("#work-tools").getByRole("button",{name:"Compute cluster",exact:true}).count()===0,
    "A member saw cluster administration");
  await page.keyboard.press("Escape");

  await page.getByLabel("Task instructions",{exact:true}).fill("Return the stable test response.");
  await page.getByRole("combobox",{name:"Target worker",exact:true}).selectOption(workstation);
  await page.getByLabel("Share this task input with eligible workers.",{exact:true}).check();
  const submission=page.waitForRequest(request=>request.method()==="POST" &&
    new URL(request.url()).pathname===`/api/cluster/member/projects/${project}/tasks`);
  await button("Queue shared task").click();
  await page.getByText("Shared task queued.",{exact:true}).waitFor();
  check((await submission).postDataJSON().max_attempts===1,"A hosted browser task allowed a duplicate model attempt after lease loss");
  const task=heading("Task queue and results").locator("..").locator("details[data-task]")
    .filter({has:page.locator("summary").filter({hasText:"Model task"})});
  const summary=task.locator(":scope > summary");
  await summary.filter({hasText:"Queued"}).click();
  await task.getByText("No connected worker matches the task requirements.",{exact:true}).waitFor();
  const id=await task.getAttribute("data-task");

  const heart=(hardware,models)=>({hardware,models,revision:"a".repeat(40)});
  await workerRequest(alternate,"heartbeat",heart({cpu_cores:4,ram_mib:8192,vram_mib:0,os:"synthetic",arch:"arm64"},[smaller]));
  await workerRequest(primary,"heartbeat",heart({cpu_cores:12,ram_mib:32768,vram_mib:16384,os:"synthetic",arch:"x86_64"},[expected]));
  check((await workerRequest(alternate,"claim",{})).task===null,"An untargeted worker claimed the queued task");
  const {task:claimed}=await workerRequest(primary,"claim",{});
  check(claimed?.id===id && claimed.model.name===expected.name,"Selected worker or model assignment was wrong");
  const lease={task_id:id,lease_token:claimed.lease_token};
  await workerRequest(primary,"checkpoint",{...lease,checkpoint:{phase:"running"}});
  await summary.filter({hasText:"Running locally"}).waitFor();
  await task.getByText(expected.name,{exact:true}).waitFor();
  const nextDraft=page.getByLabel("Task instructions",{exact:true});
  await nextDraft.fill("Keep the next draft while the queue refreshes.");
  await workerRequest(primary,"renew",lease);
  await workerRequest(primary,"finish",{
    ...lease,success:true,result:{
      answer:fixtureAnswer,model_digest:expected.digest,estimated:false,truncated:false,
      usage:{input_tokens:4,output_tokens:7,cost_usd:0},
    },
  });
  await summary.filter({hasText:"Completed"}).waitFor();
  check((await nextDraft.inputValue()).startsWith("Keep the next draft"),"Polling reset the task composer");
  await task.getByRole("button",{name:"Read shared result",exact:true}).click();
  await task.getByText(fixtureAnswer,{exact:true}).waitFor();
  check(await task.locator("script").count()===0,"A worker result was rendered as executable HTML");
  check(!((await task.textContent()).includes("undefined")),"Empty result metadata was rendered as undefined");

  await page.evaluate(()=>localStorage.setItem("relay-language","he"));
  await page.setViewportSize({width:390,height:844});
  await page.goto(new URL("/",page.url()).href);
  await signIn(browserToken,"he");
  await page.locator(`details[data-task="${id}"] > summary`).filter({hasText:"הושלמה"}).click();
  await button("קריאת תוצאה משותפת").click();
  await page.getByText(fixtureAnswer,{exact:true}).waitFor();
  await page.getByRole("combobox",{name:"מודל במחשב משותף",exact:true}).selectOption(expected.digest);
  check(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "The shared workbench overflows Hebrew mobile width");
  check(localRequests===0,"Hosted UI requested the local agent inventory");
  if (FIXTURE_CONTROL_SCREENSHOT) {
    await page.evaluate(()=>window.scrollTo(0,0));
    await page.screenshot({path:FIXTURE_CONTROL_SCREENSHOT,fullPage:true,animations:"disabled"});
  }
  await page.getByLabel("הוראות למשימה",{exact:true}).fill("בדיקה עם מודל שנבחר מראש");
  await page.getByLabel("שיתוף הקלט של המשימה עם מחשבים מורשים.",{exact:true}).check();
  const posted=page.waitForRequest(request=>
    request.url()===url("cluster/member/projects/"+project+"/tasks") && request.method()==="POST");
  await button("שליחה לתור המשותף").click();
  check((await posted).postDataJSON().requirements.model_digest===expected.digest,"Model choice did not pin the selected digest");
  await page.getByText("המשימה המשותפת הועברה לתור.",{exact:true}).waitFor();
  const evaluator=await page.request.post(url("cluster/workers"),{
    ...admin,data:{worker_id:"ui-evaluator-"+FIXTURE_SUFFIX,projects:[project],kinds:["evaluation"],max_tokens:16000},
  });
  check(evaluator.ok(),"Fixture evaluator could not be enrolled");
  const evaluationWorker=await evaluator.json();
  const evalRevision="c".repeat(40);
  await workerRequest(evaluationWorker,"heartbeat",{
    hardware:{cpu_cores:4,ram_mib:16384,vram_mib:0,os:"synthetic",arch:"arm64",strategy_evaluation:true},
    models:[expected],revision:evalRevision,
  });
  await page.evaluate(()=>localStorage.setItem("relay-language","en"));
  await page.reload();
  await signIn(FIXTURE_ADMIN_KEY);
  await page.getByRole("combobox",{name:"Shared project",exact:true}).selectOption(project);
  await shell.details(/^Shared tasks and results$/);
  await page.getByRole("combobox",{name:"Shared task type",exact:true}).selectOption("evaluation");
  await page.getByRole("combobox",{name:"Evaluation strategy",exact:true}).selectOption("dynamic");
  await page.getByLabel("Evaluation seed",{exact:true}).fill("shared-cohort");
  await page.getByRole("combobox",{name:"Target worker",exact:true}).selectOption(evaluationWorker.id);
  await page.getByRole("combobox",{name:"Shared worker model",exact:true}).selectOption(expected.digest);
  await page.getByLabel("Agent limit",{exact:true}).fill("2");
  await page.getByLabel("Parallel limit",{exact:true}).fill("1");
  await page.getByLabel("Token budget",{exact:true}).fill("14000");
  await page.getByLabel("Share this task input with eligible workers.",{exact:true}).check();
  await button("Queue shared task").click();
  await page.getByText("Shared task queued.",{exact:true}).waitFor();
  const {task:trial}=await workerRequest(evaluationWorker,"claim",{});
  check(trial?.payload?.strategy?.mode==="dynamic" && trial.payload.strategy.settings.max_parallel===1
        && trial.payload.seed==="shared-cohort" && trial.max_tokens===14000 && trial.model.digest===expected.digest,
        "The shared strategy did not preserve the selected limits, cohort or installed model");

  return "RELAY_CONTROL_PLANE_BROWSER_PASS";
};
