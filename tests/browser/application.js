async page => {
  const shell = (BROWSER_SHELL)(page);
  page.setDefaultTimeout(15000);
  const followup = FIXTURE_FOLLOWUP;
  const key = FIXTURE_ADMIN_KEY;
  const field = name => page.getByLabel(name,{exact:true});
  const button = name => page.getByRole("button",{name,exact:true});
  const text = value => page.getByText(value,{exact:true});
  const request = (path,data) => page.request.post(new URL("/api/"+path,page.url()).href,
    {headers:{Authorization:"Bearer "+key}, data});
  const ensure = (value,msg) => { if (!value) throw Error(msg); };
  const project = "equipment-room", scope = "projects/"+project;
  if (!followup) {
    ensure((await request("projects",{id:project,title:"Equipment room"})).ok(),"Project fixture creation failed");
    ensure((await request(scope+"/conversations",{title:"Equipment inventory"})).ok(),"Chat fixture creation failed");
  }
  await page.evaluate(()=>localStorage.setItem("relay-language","en")); await page.reload();
  await field("Access key").fill(key);await button("Open workbench").click();
  await shell.savedProject(project);
  await shell.conversation("Equipment inventory");
  await page.getByRole("heading",{name:"Equipment inventory",exact:true}).waitFor();
  await shell.mode("application");
  await field("Message Relay").fill(FIXTURE_GOAL);
  const streams = new Set();
  const trackStream = req => {
    const match = new URL(req.url()).pathname.match(/\/runs\/([a-f0-9]{32})\/stream$/);
    if (match) streams.add(match[1]);
  };
  page.on("request", trackStream);
  const submitted = page.waitForResponse(r=>r.url().endsWith("/messages") && r.request().method()==="POST");
  await button("Send message").click();
  const submission = await submitted;
  ensure(submission.status()===202,"Application mode was not accepted");
  const id = (await submission.json()).id;
  const run=page.locator('.chat-run[data-run-id="'+id+'"]');
  try {
    await run.locator(".run-status .badge").filter({hasText:/completed/i}).waitFor();
  } catch {
    const statuses = ["queued","running","completed","failed","cancelled","interrupted"];
    const status = value => statuses.includes(value) ? value : "unknown";
    const path = submission.url().replace(/\/messages$/, "/runs/"+id);
    const response = await page.request.get(path,{headers:{Authorization:"Bearer "+key}, timeout:2000}).catch(()=>null);
    const snapshot = response?.ok() ? await response.json() : {};
    const shown = await run.locator(".run-status .badge").allTextContents();
    const codes = ["app_busy","invalid_spec","conflict","verification_failed","budget_exhausted","deadline",
      "denied","broker_unavailable","execution_failed","model_error"];
    const code = codes.includes(snapshot.error?.code) ? snapshot.error.code : "unclassified";
    throw Error("Application completion timeout: http="+(response?.status() ?? 0)+", stored="+status(snapshot.status)+
      ", panel="+await run.count()+", badge="+status(shown[0]?.trim().toLowerCase())+
      ", stream="+streams.has(id)+", error="+code);
  } finally {
    page.off("request", trackStream);
  }
  await shell.plan();
  await text("Design source: simulated model").waitFor();
  const revision=await page.locator("p.code.break").filter({hasText:/^[0-9a-f]{64}$/}).textContent();
  await shell.projectTools();
  await page.locator("summary").filter({hasText:/^Managed application$/}).click();
  const inspection = page.waitForResponse(r => r.url().endsWith("/engineering/actions") &&
    r.request().method() === "POST" && r.request().postDataJSON()?.operation === "application.inspect");
  await button("Inspect application").click();
  const current = await (await inspection).json();
  const base = FIXTURE_BASE;
  ensure(current.revision === base && revision !== base && current.candidates.some(candidate =>
    candidate.base_revision === base && candidate.candidate_revision === revision), "Candidate has an unexpected base");
  const confirm = async name => { await button(name).click(); await button("Confirm · "+name).click(); };
  if(followup) {
    const state = async () => (await request(scope+"/engineering/actions",{operation:"application.status",arguments:{}})).json();
    const before = await state();
    await confirm("Restart application");await page.getByRole("link",{name:"Open private application"}).waitFor();
    const after = await state();
    ensure(after.status==="running" && after.revision===before.revision && after.instance_id && after.instance_id!==before.instance_id,
      "Restart did not replace the previous worker for this revision");
    await confirm("Stop application");await text("Stopped").waitFor();
  }
  await page.locator("section.note").filter({has:text(revision)}).getByRole("button",{name:"Review application candidate"}).click();
  await page.getByRole("heading",{name:"Verification receipt",exact:true}).waitFor();
  await confirm("Adopt candidate");
  await confirm("Start application");
  await page.getByRole("link",{name:"Open private application"}).waitFor();
  await confirm("Show application access");
  const secret = field("Editor password");
  ensure((await secret.getAttribute("type"))==="password" && (await secret.inputValue()).length>=32,"Private role credential not masked");
  ensure((await page.getByRole("link",{name:"Open private application"}).getAttribute("rel")).includes("noreferrer"),
    "Private link lost referrer protection");
  await field("Reveal passwords").check();
  ensure(await secret.getAttribute("type")==="text","Explicit reveal did not show the credential");
  await field("Reveal passwords").uncheck();
  await button("Hide access details").click();
  ensure(!(await field("Editor password").count()),"Closing access retained the credential field");
  await button("Check service health").click();await text("ready").waitFor();
  const exported = page.waitForResponse(r => r.url().endsWith("/engineering/actions") &&
    r.request().method() === "POST" && r.request().postDataJSON()?.operation === "application.export");
  await button("Export application").click();
  const receipt = await (await exported).json();
  const link = await page.getByRole("link",{name:"Download application ZIP"}).getAttribute("href");
  const fact = label => page.getByText(label,{exact:true}).locator("+ dd").textContent();
  const digest = await fact("ZIP SHA-256");
  const release = await fact("Release ID");
  ensure(receipt.revision === revision && receipt.delivery?.download_url === link &&
    receipt.delivery.sha256 === digest && receipt.release_id === release, "Export differs from its receipt");
  await button("View lifecycle log").click();
  await page.getByRole("listitem").filter({hasText:" · started · "+revision}).waitFor();
  return {marker:"RELAY_APP_MANAGEMENT_PASS", link, digest, release, revision, bytes:receipt.delivery.bytes};
}
