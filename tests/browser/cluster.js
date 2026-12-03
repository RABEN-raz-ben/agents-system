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

  await shell.details(/^Invite a member and computer$/);
  await page.getByLabel("Member identifier",{exact:true}).fill(FIXTURE_CLUSTER_NODE + "-guest");
  await page.getByLabel("Invited computer identifier",{exact:true}).fill(FIXTURE_CLUSTER_NODE + "-guest-pc");
  await page.getByLabel("Submit tasks",{exact:true}).check();
  await button("Create invitation").click();
  const invitationCode=page.getByLabel("Invitation code",{exact:true});
  await invitationCode.waitFor();
  check((await invitationCode.getAttribute("type"))==="password","Invitation appeared unmasked");
  await button("Show invitation code").click();
  check((await invitationCode.getAttribute("type"))==="text","Invitation could not be revealed explicitly");
  await button("Hide invitation").click();
  check(await invitationCode.count()===0,"The invitation remained in the UI after hiding it");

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
    await page.setViewportSize({width:390,height:2100});
    await heading("מחשבים").locator("..").locator(`[data-worker="${FIXTURE_CLUSTER_NODE}"] > summary`).click();
    await heading("אשכול מחשוב").evaluate(node=>node.focus({preventScroll:true}));
    await heading("אשכול מחשוב").locator("..").screenshot({path:FIXTURE_CLUSTER_SCREENSHOT,animations:"disabled"});
  }
  // The real central fixture above tests DB-backed invitation issuance. These
  // proxy responses exercise what the independently installed local UI displays.
  let connection="unpaired";
  const states={configured:true,coordinator_url:"https://coordinator.example",cluster_id:"c".repeat(32),
    member_id:"fixture-member",worker_id:"fixture-peer",projects:[FIXTURE_CLUSTER_PROJECT],permissions:["submit","share"],
    pending:1,conflicts:0,worker_enabled:true};
  const sent=[];
  const staged=[];
  const peerInvite="a".repeat(43);
  await page.route(/\/api\/projects\/[^/]+\/knowledge\?limit=100$/,intercepted=>intercepted.fulfill({json:[
    {id:"f".repeat(32),title:"Local fixture note",content:"Approved local fixture",scope:"shared",kind:"note"},
    {id:"e".repeat(32),title:"Private fixture note",content:"Private local fixture",scope:"private",kind:"note"},
  ]}));
  await page.route("**/api/session",async intercepted=>{
    const reply=await intercepted.fetch();
    const session=await reply.json();
    await intercepted.fulfill({response:reply,json:{...session,features:{...session.features,cluster_peer:true}}});
  });
  await page.route("**/api/cluster-peer/**",async intercepted=>{
    const request=intercepted.request();
    const path=new URL(request.url()).pathname;
    if (path.endsWith("/state")) return intercepted.fulfill({json:{...states,status:connection}});
    if (path.endsWith("/join")) {
      check(request.postDataJSON().code===peerInvite,"Peer submitted unexpected invitation data");
      connection="connected";
      return intercepted.fulfill({json:{...states,status:connection}});
    }
    if (path.endsWith("/knowledge")) return intercepted.fulfill({json:{knowledge:[{
      id:"note",body:{title:"Shared fixture note",body:"Approved fixture knowledge",verification:"verified"},
    }]}});
    if (path.endsWith("/evaluations")) return intercepted.fulfill({json:{evaluations:[]}});
    if (path.endsWith("/workers")) return intercepted.fulfill({json:{workers:[]}});
    if (path.endsWith("/tasks") && request.method()==="POST") {
      sent.push(request.postDataJSON());
      if (sent.length===1) return intercepted.fulfill({status:503,json:{detail:"Temporary coordinator failure"}});
      return intercepted.fulfill({status:202,json:{id:"fixture-task"}});
    }
    if (path.endsWith("/tasks")) return intercepted.fulfill({json:{tasks:[]}});
    if (path.endsWith("/local-note")) {
      staged.push(request.postDataJSON());
      states.pending++;
      return intercepted.fulfill({status:202,json:{status:"queued"}});
    }
    if (path.endsWith("/sync")) {
      states.pending=0;
      return intercepted.fulfill({json:{pending:0}});
    }
    return intercepted.fulfill({status:404,json:{detail:"Fixture route unavailable"}});
  });
  await page.evaluate(()=>localStorage.setItem("relay-language","en"));
  await page.reload();
  await page.getByLabel("Access key",{exact:true}).fill(FIXTURE_ADMIN_KEY);
  await button("Open workbench").click();
  await shell.navigate("Shared Relay");
  const peerCode=page.getByLabel("Invitation code",{exact:true});
  await peerCode.fill(peerInvite);
  await button("Join shared Relay").click();
  await page.getByText("Shared fixture note",{exact:false}).waitFor();
  check(await peerCode.count()===0,"Joined UI retained invitation code");
  await shell.details(/^Queue shared task$/);
  await page.getByLabel("Shared prompt",{exact:true}).fill("Synthetic shared prompt.");
  await page.getByLabel("Share this task input with eligible workers.",{exact:true}).check();
  await button("Queue shared task").click();
  await page.getByText("Submission could not be confirmed.",{exact:false}).waitFor();
  await button("Queue shared task").click();
  await page.getByText("Shared task queued.",{exact:true}).waitFor();
  check(sent.length===2 && sent[0].request_key===sent[1].request_key,"Peer retried with a different request key");
  await button("Sync pending records").click();
  await heading("Shared knowledge").waitFor();
  await button("Sync pending records").waitFor({state:"hidden"});
  if (FIXTURE_PEER_SCREENSHOT) {
    await shell.account("עברית");
    await heading("ידע משותף").waitFor();
    await page.setViewportSize({width:390,height:1160});
    await heading("Relay משותפת").evaluate(node=>node.focus({preventScroll:true}));
    await heading("Relay משותפת").locator("..").screenshot({path:FIXTURE_PEER_SCREENSHOT,animations:"disabled"});
    await shell.account("English");
    await heading("Shared knowledge").waitFor();
  }

  connection="offline";
  await button("Refresh shared workspace").click();
  await page.getByText("Local work stays separate.",{exact:false}).waitFor();
  check(await button("Queue shared task").count()===0,"Offline peer fell through to a local queue");
  check(await page.getByText("Shared fixture note",{exact:false}).count()===0,"Offline peer showed stale shared records");
  await shell.details(/^Share a local record$/);
  const visibleOptions=page.getByLabel("Shared local note",{exact:true}).getByRole("option");
  await visibleOptions.filter({hasText:"Local fixture note"}).waitFor({state:"attached"});
  check(await visibleOptions.filter({hasText:"Private fixture note"}).count()===0,"Private note appeared among transferable records");
  await page.getByLabel("Approve sharing this record for review.",{exact:true}).check();
  await button("Queue record for sync").click();
  await page.getByText("Record queued for synchronization.",{exact:true}).waitFor();
  check(staged.length===1 && staged[0].note_id==="f".repeat(32),"The peer did not stage the explicitly selected note");
  check(await button("Sync pending records").count()===0,"Offline peer offered to transmit pending records");
  await shell.account("עברית");
  await heading("המתאם המשותף").waitFor();
  await page.setViewportSize({width:390,height:844});
  check(await page.evaluate(()=>document.documentElement.dir==="rtl" && document.documentElement.scrollWidth<=innerWidth),
    "Hebrew companion view overflows mobile width");
  return "RELAY_CLUSTER_BROWSER_PASS";
}
