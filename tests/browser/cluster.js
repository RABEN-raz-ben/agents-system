async page => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(12000);
  const button = name => page.getByRole("button",{name,exact:true});
  const heading = name => page.getByRole("heading",{name,exact:true});
  const check = (condition, description) => { if (!condition) throw new Error(description); };
  const route = path => new URL("/api/cluster/" + path,page.url()).href;
  check((await page.request.get(route("overview"))).status()===401,"Anonymous cluster access");
  check((await page.request.get(route("overview"),{
    headers:{Authorization:"Bearer " + FIXTURE_OPERATOR_KEY},
  })).status()===403,"Operator could read cluster overview");

  await page.evaluate(()=>localStorage.setItem("relay-language","en"));
  await page.reload();
  await page.getByLabel("Access key",{exact:true}).fill(FIXTURE_ADMIN_KEY);
  await button("Open workbench").click();
  await shell.project(FIXTURE_CLUSTER_PROJECT);
  await shell.navigate("Compute cluster");
  await heading("Coordinator database").waitFor();
  await button("Enable sharing for this project").click();
  await page.getByText("Project sharing enabled.",{exact:true}).waitFor();

  const workers = heading("Workers").locator("..");
  const enroll = workers.getByText("Enroll worker",{exact:true}).first();
  await enroll.click();
  await workers.getByLabel("Worker identifier",{exact:true}).fill(FIXTURE_CLUSTER_NODE);
  await workers.locator("form").getByRole("button",{name:"Enroll worker",exact:true}).click();
  const credential = workers.getByLabel("Worker key",{exact:true});
  await credential.waitFor();
  const oldKey = await credential.inputValue();
  const workerRequest = (action,key,data) => page.request.post(route("worker/"+action),{
    headers:{Authorization:"Bearer " + key,"X-Relay-Worker":FIXTURE_CLUSTER_NODE},data,
  });
  const inventory = {
    hardware:{cpu_cores:4,ram_mib:8192,vram_mib:0,os:"synthetic",arch:"arm64"},
    models:[{provider:"local",name:"synthetic-small",digest:"sha256:"+"a".repeat(64),context_tokens:8192}],
    revision:"a".repeat(40),
  };
  const heartbeat = await workerRequest("heartbeat",oldKey,inventory);
  check(heartbeat.status()===200,"Worker heartbeat was denied");
  await button("Hide key").click();
  check(await credential.count()===0,"Worker key remained on the page");

  const [refresh] = await Promise.all([page.waitForResponse(response=>response.url()===route("overview")),
    button("Refresh").click()]);
  const resumed = (await refresh.json()).workers.find(row=>row.id===FIXTURE_CLUSTER_NODE);
  check(resumed?.available===true,"Refreshed PostgreSQL status did not report the heartbeat");
  const machine = workers.locator(`[data-worker="${FIXTURE_CLUSTER_NODE}"]`);
  await machine.locator(":scope > summary").filter({hasText:"Online"}).waitFor();
  await machine.locator(":scope > summary").click();
  await machine.getByText("synthetic-small",{exact:true}).waitFor();
  await machine.locator("dd").filter({hasText:"8,192 MiB"}).waitFor();

  const queue = heading("Distributed tasks").locator("..");
  await queue.getByText("Queue task",{exact:true}).first().click();
  await queue.getByLabel("Task type",{exact:true}).selectOption("evaluation");
  await queue.getByLabel("Approve sharing this input with eligible workers.",{exact:true}).check();
  await queue.locator("form").getByRole("button",{name:"Queue task",exact:true}).click();
  const queued = queue.locator(`[data-task][data-project="${FIXTURE_CLUSTER_PROJECT}"]`).filter({hasText:/Evaluation.*Queued/}).first();
  const taskId=await queued.getAttribute("data-task");
  const task=queue.locator(`[data-task="${taskId}"]`);
  await task.locator(":scope > summary").click();
  await task.getByRole("button",{name:"Cancel task",exact:true}).click();
  await task.locator(":scope > summary").filter({hasText:"Cancelled"}).waitFor();

  await machine.getByRole("button",{name:"Pause",exact:true}).click();
  await machine.locator(":scope > summary").filter({hasText:"Paused"}).waitFor();
  await shell.details(/^Worker policy$/,machine);
  await machine.getByLabel("Maximum tokens per task",{exact:true}).fill("10240");
  await machine.getByRole("button",{name:"Save permissions",exact:true}).click();
  await machine.getByText("10240",{exact:true}).waitFor();
  await shell.details(/^Worker policy$/,machine);
  await machine.getByLabel("Revoke the current key when issuing its replacement.",{exact:true}).check();
  await machine.getByRole("button",{name:"Rotate worker key",exact:true}).click();
  await credential.waitFor();
  const replacement = await credential.inputValue();
  check(replacement!==oldKey,"Credential rotation returned the original key");
  check((await workerRequest("claim",oldKey,{})).status()===401,"Retired key still authenticated");
  const freshHeartbeat = await workerRequest("heartbeat",replacement,inventory);
  check(freshHeartbeat.status()===200 && (await freshHeartbeat.json()).active===false,"Replacement key or pause state failed");
  const pausedClaim = await workerRequest("claim",replacement,{});
  check(pausedClaim.status()===200 && (await pausedClaim.json()).task===null,"Paused worker was permitted to claim work");
  await button("Hide key").click();

  await shell.account("עברית");
  await heading("מסד הנתונים של המתאם").waitFor();
  await page.setViewportSize({width:390,height:844});
  check(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "Hebrew cluster dashboard overflows mobile width");
  if (FIXTURE_CLUSTER_SCREENSHOT){
    await page.setViewportSize({width:390,height:1160});
    await heading("מחשבים").locator("..").locator(`[data-worker="${FIXTURE_CLUSTER_NODE}"] > summary`).click();
    await page.evaluate(()=>document.activeElement?.blur());
    await heading("אשכול מחשוב").locator("..").screenshot({path:FIXTURE_CLUSTER_SCREENSHOT,animations:"disabled"});
  }
  return "RELAY_CLUSTER_BROWSER_PASS";
}
