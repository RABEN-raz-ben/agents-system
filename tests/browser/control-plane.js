async page => {
  const shell=(BROWSER_SHELL)(page);
  page.setDefaultTimeout(15000);
  const check=(condition,message)=>{ if (!condition) throw new Error(message); };
  const url=path=>new URL("/api/"+path,page.url()).href;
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
  const task=heading("Task queue and results").locator("..").locator("details[data-task]");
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
