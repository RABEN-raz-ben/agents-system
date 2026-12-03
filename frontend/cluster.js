import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";
import { clusterInvitations } from "./cluster-invitations.js";
import { clusterLearning } from "./cluster-learning.js";
import { clusterUsers } from "./cluster-users.js";

const statusNames = {
  queued: ["Queued", "בתור"],
  leased: ["Leased", "הוקצתה"],
  running: ["Running", "בביצוע"],
  succeeded: ["Completed", "הושלמה"],
  failed: ["Failed", "נכשלה"],
  cancelled: ["Cancelled", "בוטלה"],
  uncertain: ["Needs review", "דורשת בדיקה"],
  blocked: ["Blocked", "חסומה"],
};
const taskKinds = {prompt: ["Model task", "משימת מודל"], workflow: ["Relay workflow", "תהליך עבודה של Relay"],
  evaluation: ["Evaluation", "הערכה"], learning: ["Learning experiment", "ניסוי למידה"], fixture: ["Control", "בקרה"]};
const title = (labels, value) => labels[value] ? t(...labels[value]) : String(value ?? "—");
const time = value => value ? new Date(value).toLocaleString(document.documentElement.lang) : "—";
const number = value => new Intl.NumberFormat(document.documentElement.lang).format(value);
const leftToRight = value => "\u2066" + value + "\u2069";
const ratio = (value, limit) => leftToRight(number(value) + " / " + number(limit));
const mib = value => typeof value === "number" ? leftToRight(number(value) + " MiB") : "—";
const short = value => typeof value === "string" ? value.slice(0, 12) : "—";
const pair = (en, he, value) => [t(en, he), value];
const choices = options => options.map(([value, label]) => el("option", {value}, label));
const numeric = (min, max, value) => el("input", {type:"number",min,max,value,required:true});
const privateToken = token => el("input", {type:"password",value:token,readonly:true,autocomplete:"off",spellcheck:"false",
  "aria-label":t("Worker key", "מפתח מחשב")});

function inventory(worker, update, credentials, hosted) {
  const hardware = worker.hardware || {};
  const availability = !worker.active ? t("Paused","מושהה") : worker.available ? t("Online","מחובר") : t("Offline","מנותק");
  const control = button(worker.active ? t("Pause","השהיה") : t("Resume","המשך"),
    event => update(event.currentTarget, "workers/" + encodeURIComponent(worker.id), "PATCH", {active:!worker.active}));
  return el("details",{class:"note","data-worker":worker.id},
    el("summary",{},el("bdi",{},worker.id)," · ",availability),
    facts([
      pair("System","מערכת",[hardware.os,hardware.arch].filter(Boolean).join(" / ") || "—"),
      pair("CPU cores","ליבות CPU",hardware.cpu_cores),
      pair("RAM","זיכרון RAM",mib(hardware.ram_mib)),pair("VRAM","זיכרון VRAM",mib(hardware.vram_mib)),
      pair("Available RAM","זיכרון RAM פנוי",mib(hardware.available_ram_mib)),
      pair("Available VRAM","זיכרון VRAM פנוי",mib(hardware.available_vram_mib)),
      pair("Reported CPU load","עומס מעבד מדווח",typeof hardware.load_percent === "number" ?
        number(hardware.load_percent) + "%" : null),
      pair("Active / allowed tasks","משימות פעילות / מותרות",ratio(worker.active_leases ?? 0,worker.max_parallel)),
      pair("Token ceiling","תקרת טוקנים",worker.max_tokens),
      pair("Last heartbeat","אות חיים אחרון",time(worker.last_seen)),
      pair("Projects","פרויקטים",(worker.projects || []).join(", ")),
      pair("Allowed tasks","משימות מורשות",(worker.kinds || []).map(kind=>title(taskKinds,kind)).join(", ")),
      pair("Git revision","גרסת Git",short(worker.revision)),
    ]),
    worker.models?.length ? el("ul",{},worker.models.map(model=>el("li",{},
      el("bdi",{},model.name)," · ",model.provider," · ",short(model.digest?.replace(/^sha256:/,"")),
      model.context_tokens ? " · " + model.context_tokens + " " + t("context tokens","טוקנים בהקשר") : "",
      model.quantization ? " · " + model.quantization : ""))) : null,
    actions(control),
    !worker.active && !worker.active_leases ? workerPolicy(worker,update,credentials,hosted) : null);
}

function taskRow(task, update, inspect) {
  const canCancel = ["queued","leased","running"].includes(task.status);
  const output = el("div",{class:"stack","aria-live":"polite"});
  return el("details",{class:"note","data-task":task.id,"data-project":task.project},
    el("summary",{},title(taskKinds,task.kind)," · ",title(statusNames,task.status)," · ",el("bdi",{},short(task.id))),
    facts([pair("Task identifier","מזהה משימה",task.id), pair("Project","פרויקט",task.project),
      pair("Worker","מחשב",task.worker_id), pair("Attempt","ניסיון",task.attempt), pair("Updated","עודכן",time(task.updated_at)),
      ...(task.error ? [pair("Status code","קוד מצב",task.error)] : [])]),
    task.status==="succeeded" ? actions(button(t("Read result","קריאת תוצאה"), event=>
      inspect(task,event.currentTarget,output))) : null, output,
    canCancel ? actions(button(t("Cancel task","ביטול משימה"), event=>update(event.currentTarget,
      "projects/" + encodeURIComponent(task.project) + "/tasks/" + encodeURIComponent(task.id) + "/cancel","POST",{}))) : null);
}

function grantFields(initial, hosted) {
  const projects = el("input",{required:true,maxlength:800,value:initial.projects.join(", "),autocomplete:"off"});
  const parallel = numeric(1,4,initial.max_parallel);
  const budget = numeric(1,96_000,initial.max_tokens);
  const kinds = ["prompt","evaluation","learning",...(hosted || initial.kinds.includes("workflow") ? ["workflow"] : []),
    ...(initial.kinds.includes("fixture") ? ["fixture"] : [])];
  const allowed = kinds.map(kind=>[kind,el("input",{type:"checkbox",checked:initial.kinds.includes(kind)})]);
  const warning = el("p",{role:"alert",hidden:true});
  return {
    controls:[
      field(t("Project identifiers, separated by commas","מזהי פרויקטים מופרדים בפסיקים"),projects),
      field(t("Maximum parallel tasks","משימות במקביל"),parallel),
      field(t("Maximum tokens per task","טוקנים למשימה"),budget),
      el("div",{class:"actions"},allowed.map(([kind,input])=>field(title(taskKinds,kind),input))),warning,
    ],
    value:()=>{
      const selectedProjects=projects.value.split(",").map(value=>value.trim()).filter(Boolean);
      const selectedKinds=allowed.filter(([,input])=>input.checked).map(([kind])=>kind);
      warning.hidden=Boolean(selectedProjects.length && selectedKinds.length);
      if (!warning.hidden) {
        warning.textContent=t("Choose at least one project and task type.","יש לבחור לפחות פרויקט אחד וסוג משימה אחד.");
        return null;
      }
      return {projects:selectedProjects,kinds:selectedKinds,max_parallel:parallel.valueAsNumber,max_tokens:budget.valueAsNumber};
    },
  };
}

function showCredential(credentials, registered) {
  if (!registered?.token) return;
  const key = privateToken(registered.token);
  const clipboard = el("span",{role:"status"});
  credentials.replaceChildren(el("p",{},el("bdi",{},registered.id)," · ",
    t("This key is shown once.","המפתח מוצג פעם אחת.")),
    field(t("Worker key","מפתח מחשב"),key),
    actions(button(t("Copy worker key","העתקת מפתח המחשב"),async()=>{
      try {
        await navigator.clipboard.writeText(key.value);
        clipboard.textContent=t("Copied","הועתק");
      } catch { key.select(); }
    }),button(t("Hide key","הסתרת המפתח"),()=>credentials.replaceChildren()),clipboard));
  credentials.scrollIntoView({block:"nearest"});
}

function enrollment(project, update, credentials, hosted) {
  const workerId = el("input",{required:true,maxlength:64,pattern:"[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}",autocomplete:"off"});
  const grants = grantFields({projects:[project],kinds:["prompt","evaluation"],max_parallel:1,max_tokens:12000},hosted);
  const submit = el("button",{type:"submit",class:"primary"},t("Enroll worker","רישום מחשב"));
  return el("form",{class:"form stack",onsubmit:async event=>{
    event.preventDefault();
    const value=grants.value();
    if (!value) return;
    credentials.replaceChildren();
    const registered = await update(submit,"workers","POST",{worker_id:workerId.value,...value});
    if (registered?.token) {
      showCredential(credentials,registered);
      event.target.reset();
    }
  }},field(t("Worker identifier","מזהה המחשב"),workerId),grants.controls,actions(submit));
}

function workerPolicy(worker, update, credentials, hosted) {
  const grants = grantFields(worker,hosted);
  const path = "workers/"+encodeURIComponent(worker.id);
  const submit = el("button",{type:"submit",class:"primary"},t("Save permissions","שמירת הרשאות"));
  const confirm = el("input",{type:"checkbox",required:true});
  const rotate = el("button",{type:"submit"},t("Rotate worker key","החלפת מפתח המחשב"));
  return el("details",{class:"note"},el("summary",{},t("Worker policy","הרשאות מחשב")),
    el("form",{class:"form stack",onsubmit:async event=>{
      event.preventDefault();
      const value=grants.value();
      if (!value) return;
      await update(submit,path+"/grants","PATCH",value);
    }},grants.controls,actions(submit)),
    el("form",{class:"form stack",onsubmit:async event=>{
      event.preventDefault();
      const result=await update(rotate,path+"/rotate-key","POST");
      showCredential(credentials,result);
    }},field(t("Revoke the current key when issuing its replacement.","ביטול המפתח הקיים עם הנפקת המפתח החלופי."),confirm),
      actions(rotate)));
}

function enqueue(project, update, status) {
  const kind = el("select",{"aria-label":t("Task type","סוג משימה")},choices([["prompt",title(taskKinds,"prompt")],["evaluation",title(taskKinds,"evaluation")]]));
  const prompt = el("textarea",{maxlength:12000,rows:4,required:true});
  const profile = el("select",{"aria-label":t("Evaluation profile","פרופיל הערכה")},choices([["quick",t("Quick","מהירה")],["standard",t("Standard","רגילה")],
    ["deep",t("Deep","מעמיקה")],["release",t("Release","גרסת שחרור")]]));
  const model = el("input",{maxlength:120,autocomplete:"off"});
  const rev = el("input",{pattern:"[a-f0-9]{40}",maxlength:40,autocomplete:"off"});
  const promptBox = field(t("Prompt","בקשה"),prompt);
  const profileBox = field(t("Evaluation profile","פרופיל הערכה"),profile);
  const confirm = el("input",{required:true,type:"checkbox"});
  const submit = el("button",{type:"submit",class:"primary"},t("Queue task","שליחה לתור"));
  const toggle = () => {
    const evaluation = kind.value==="evaluation";
    promptBox.hidden=evaluation;
    profileBox.hidden=!evaluation;
    prompt.required=!evaluation;
  };
  kind.addEventListener("change",toggle);
  toggle();
  let requestKey;
  let previousBody;
  const randomId = () => crypto.randomUUID?.() ?? Date.now()+"-"+Math.random().toString(16).slice(2);
  return el("form",{class:"form stack",onsubmit:async event=>{
    event.preventDefault();
    const payload = kind.value==="evaluation"
      ? {profile:profile.value,family_ids:[],seed:previousBody?.seed || randomId()}
      : {prompt:prompt.value};
    const requirements = {};
    if (model.value.trim()) requirements.model_name=model.value.trim();
    if (rev.value.trim()) requirements.revision=rev.value.trim();
    const request = {kind:kind.value,payload,requirements};
    const snapshot = JSON.stringify(request);
    if (snapshot!==previousBody?.snapshot) {
      requestKey=randomId();
      previousBody={snapshot,seed:payload.seed};
    }
    const result = await update(submit,"projects/"+encodeURIComponent(project)+"/tasks","POST",{request_key:requestKey,...request});
    if (result) {
      requestKey=undefined;previousBody=undefined;event.target.reset();toggle();
      status.textContent=t("Task queued.","המשימה הועברה לתור.");
    }
  }},
  field(t("Task type","סוג משימה"),kind),promptBox,profileBox,
  el("details",{class:"note"},el("summary",{},t("Worker requirements","דרישות למחשב")),
    field(t("Model name","שם המודל"),model),field(t("Exact Git revision","גרסת Git מדויקת"),rev)),
  field(t("Approve sharing this input with eligible workers.","אישור שיתוף הקלט עם מחשבים מורשים."),confirm),
  actions(submit));
}

export function clusterPage(view, project,{hosted=false,chooseProject}={}) {
  const life = new AbortController();
  const status = el("p",{role:"status","aria-live":"polite"});
  const health = el("div",{class:"stack"});
  const machines = el("div",{class:"stack"});
  const tasks = el("div",{class:"stack"});
  const records = el("div",{class:"stack"});
  const credentials = el("div",{class:"stack"});
  const scope = el("select",{"aria-label":t("Cluster scope","היקף האשכול"),onchange:load},
    choices([["project",t("Current project","הפרויקט הנוכחי")],["all",t("All projects","כל הפרויקטים")]]));
  const projectPath = "projects/" + encodeURIComponent(project);
  const learning = clusterLearning(projectPath, life.signal);
  const refresh = button(t("Refresh","רענון"),load);
  const register = button(t("Enable sharing for this project","הפעלת שיתוף לפרויקט"), async event=>{
    const result = await update(event.currentTarget,projectPath,"PUT");
    if (result) status.textContent=t("Project sharing enabled.","השיתוף לפרויקט הופעל.");
  });
  const createProject = ()=>{
    const id=el("input",{required:true,autocomplete:"off",dir:"ltr",maxlength:48,pattern:"[A-Za-z0-9][A-Za-z0-9_\\-]{0,47}"});
    const submit=el("button",{type:"submit",class:"primary"},t("Create shared project","יצירת פרויקט משותף"));
    return el("details",{class:"note"},el("summary",{},t("Create shared project","יצירת פרויקט משותף")),
      el("form",{class:"form stack",onsubmit:async event=>{
        event.preventDefault();
        const next=id.value.trim();
        const result=await update(submit,"projects/"+encodeURIComponent(next),"PUT");
        if (!result) return;
        id.value="";
        if (next!==project) chooseProject(next);
        else status.textContent=t("Shared project is ready.","הפרויקט המשותף זמין.");
      }},field(t("Project identifier","מזהה פרויקט"),id),actions(submit)));
  };
  view.append(actions(refresh,!hosted && register,field(t("Cluster scope","היקף האשכול"),scope)),status,health,
    hosted && panel(t("Shared projects","פרויקטים משותפים"),createProject()),
    learning.section,
    hosted && clusterUsers(project,life.signal),
    clusterInvitations(project,life.signal,load,{hosted}),
    el("div",{class:"schedule-dashboard"},
      panel(t("Workers","מחשבים"),machines,
        el("details",{class:"note"},el("summary",{},t("Enroll worker","רישום מחשב")),
          enrollment(project,update,credentials,hosted)),credentials),
      panel(t("Distributed tasks","משימות מבוזרות"),tasks,
        !hosted && el("details",{class:"note"},el("summary",{},t("Queue task","שליחה לתור")),enqueue(project,update,status)))),
    panel(t("Shared evaluation and knowledge","הערכה וידע משותפים"),records));

  async function inspect(task,control,output) {
    if (control.disabled) return;
    control.disabled=true;
    try {
      const detail = await api("cluster/projects/"+encodeURIComponent(task.project)+"/tasks/"+
        encodeURIComponent(task.id),"GET",undefined,life.signal,{localErrors:true});
      if (life.signal.aborted) return;
      output.replaceChildren(el("pre",{class:"break"},
        typeof detail.result?.text === "string" ? detail.result.text : JSON.stringify(detail.result,null,2)));
      if (detail.review_digest) output.append(actions(button(t("Publish reviewed evaluation","פרסום הערכה שנבדקה"),async event=>{
        const published = await update(event.currentTarget,"projects/"+encodeURIComponent(task.project)+"/tasks/"+
          encodeURIComponent(task.id)+"/publish-evaluation","POST",{digest:detail.review_digest});
        if (published && !life.signal.aborted) status.textContent=t("Evaluation published.","ההערכה פורסמה.");
      })));
    } catch {
      if (!life.signal.aborted) output.textContent=t("Result unavailable.","התוצאה אינה זמינה.");
    } finally { if (!life.signal.aborted) control.disabled=false; }
  }

  async function update(control,path,method,body) {
    if (control.disabled) return;
    control.disabled=true;
    try {
      const result = await api("cluster/"+path,method,body,life.signal,{localErrors:true});
      if (!life.signal.aborted) load({quiet:true});
      return life.signal.aborted ? null : result;
    } catch {
      if (!life.signal.aborted) status.textContent=t("The coordinator rejected the action.","הפעולה נדחתה על ידי המתאם.");
      return null;
    } finally { if (!life.signal.aborted) control.disabled=false; }
  }

  async function load(options) {
    if (refresh.disabled) return;
    refresh.disabled=true;
    const quiet=options?.quiet;
    if (!quiet) status.textContent=t("Loading coordinator status…","מצב המתאם בטעינה…");
    const request = path => api("cluster/"+path,"GET",undefined,life.signal,{allowMissing:true,localErrors:true});
    try {
      const [overview] = await Promise.allSettled([request("overview")]);
      if (life.signal.aborted) return;
      if (overview.status==="rejected") {
        health.replaceChildren();
        machines.replaceChildren();tasks.replaceChildren();records.replaceChildren();
        learning.unavailable();
        status.textContent=t("Coordinator database is unavailable.","מסד הנתונים של המתאם אינו זמין.");
        return;
      }
      const data = overview.value;
      const registered=data.projects?.find(row=>row.id===project);
      learning.refresh(Boolean(registered));
      const db = data.database;
      const recovery = data.recovery || {};
      const budgets = Object.fromEntries((data.budgets || []).map(row=>[row.scope,row.reserved_tokens]));
      const budget = registered?.daily_tokens;
      if (!quiet) status.textContent="";
      health.replaceChildren(panel(t("Coordinator database","מסד הנתונים של המתאם"),
        facts([pair("Status","מצב",db.ready ? t("Ready","זמין") : t("Unavailable","לא זמין")),
          pair("Schema version","גרסת סכמה",db.schema), pair("Storage used","נפח אחסון בשימוש",mib(typeof db.bytes==="number" ? Math.round(db.bytes / 1048576) : null)),
          pair("Expiry","תאריך תפוגה",time(db.expires_at)),
          pair("Last backup receipt","אישור גיבוי אחרון",time(recovery.backup_written)),
          pair("Last restore receipt","אישור שחזור אחרון",time(recovery.database_restored)),
          pair("Cluster tokens reserved today","טוקנים שהוקצו היום באשכול",ratio(budgets["*"] ?? 0,data.policy.daily_tokens)),
          ...(budget ? [pair("Project tokens reserved today","טוקנים שהוקצו היום לפרויקט",ratio(budgets[project] ?? 0,budget))] : [])]),
        db.expiry_warning ? el("p",{role:"status"},t("Database expiry is less than a week away.","נותר פחות משבוע עד תפוגת המסד.")) : null,
        db.storage_warning ? el("p",{role:"status"},t("Storage is nearing its configured ceiling.","נפח האחסון מתקרב לתקרה שהוגדרה.")) : null));
      const shownWorkers = scope.value==="all" ? data.workers : data.workers.filter(row=>(row.projects || []).includes(project));
      const shownTasks = scope.value==="all" ? data.tasks : data.tasks.filter(row=>row.project===project);
      const openWorkers = new Set([...machines.querySelectorAll("details[open]")].map(row=>row.dataset.worker));
      const openTasks = new Set([...tasks.querySelectorAll("details[open]")].map(row=>row.dataset.task));
      machines.replaceChildren(...(shownWorkers.length ? shownWorkers.map(row=>{
        const detail=inventory(row,update,credentials,hosted);detail.open=openWorkers.has(row.id);return detail;
      }) :
        [el("p",{class:"muted"},t("No enrolled workers.","טרם נרשמו מחשבים."))]));
      tasks.replaceChildren(...(shownTasks.length ? shownTasks.map(row=>{
        const detail=taskRow(row,update,inspect);detail.open=openTasks.has(row.id);return detail;
      }) :
        [el("p",{class:"muted"},t("No distributed tasks.","אין משימות מבוזרות."))]));
      if (!hosted || registered) {
        const [evaluation,knowledge,pending]=await Promise.allSettled([
          request(projectPath+"/evaluations"),request(projectPath+"/knowledge"),
          request(projectPath+"/member-evaluations"),
        ]);
        if (!life.signal.aborted) renderShared(evaluation,knowledge,pending);
      } else {
        records.replaceChildren(el("p",{class:"muted"},t("Select a registered shared project.","יש לבחור פרויקט משותף רשום.")));
      }
    } catch {
      if (!life.signal.aborted) status.textContent=t("Coordinator status unavailable.","מצב המתאם אינו זמין.");
    } finally { if (!life.signal.aborted) refresh.disabled=false; }
  }

  function renderShared(evaluation,knowledge,pending) {
    const evaluations = evaluation.status==="fulfilled" ? evaluation.value.evaluations : [];
    const items = knowledge.status==="fulfilled" ? knowledge.value.knowledge : [];
    const submissions = pending.status==="fulfilled" ? pending.value.evaluations : [];
    records.replaceChildren(facts([
      pair("Project","פרויקט",project), pair("Recorded evaluations","הערכות שנשמרו",evaluations.length),
      pair("Shared knowledge records","רשומות ידע משותפות",items.length),
      pair("Member evaluations awaiting review","הערכות משתמשים הממתינות לבדיקה",submissions.length),
    ]),
    ...evaluations.map(row=>el("details",{class:"note"},el("summary",{},el("bdi",{},short(row.id)),
      " · ",row.body.model || t("Evaluator controls","בקרות הבודק")," · ",row.summary.passed+"/"+row.summary.scored),
      facts([pair("Worker","מחשב",row.body.node),pair("Mode","אופן ביצוע",row.body.mode),
        pair("Evidence","סוג ראיות",row.body.evidence),
        pair("Git revision","גרסת Git",short(row.body.revision)),pair("Completed","הושלמה",time(row.body.ended_at))]))),
    ...submissions.map(memberSubmission),
    ...items.map(row=>el("p",{},row.body?.title || row.id," · ",
      row.body?.verification==="verified" ? t("Verified","מאומת") : row.body?.verification==="stale" ?
        t("Stale","לא עדכני") : t("Unverified","טרם אומת"))),
    ...(evaluation.status==="rejected" || knowledge.status==="rejected" ?
      [el("p",{class:"muted"},t("Shared records for this project are not available.","הרשומות המשותפות לפרויקט אינן זמינות."))] : []));
  }

  function memberSubmission(row) {
    const record=row.body || {};
    const families=Object.values(record.families || {});
    const passed=families.reduce((total,group)=>total+(group.passed || 0),0);
    const scored=families.reduce((total,group)=>total+(group.scored || 0),0);
    const confirmed=el("input",{type:"checkbox",required:true});
    const publish=el("button",{type:"submit"},t("Publish member evaluation","פרסום הערכת משתמש"));
    return el("details",{class:"note","data-member-evaluation":row.id},el("summary",{},
      t("Pending member evaluation","הערכת משתמש ממתינה")," · ",el("bdi",{},row.member_id)," · ",ratio(passed,scored)),
      facts([pair("Model","מודל",record.model),pair("Evidence","סוג ראיות",record.evidence),
        pair("Git revision","גרסת Git",short(record.revision)),pair("Submitted","הוגשה",time(row.submitted_at)),
        pair("Receipt digest","גיבוב הקבלה",row.digest)]),
      el("form",{class:"form stack",onsubmit:async event=>{
        event.preventDefault();
        const published=await update(publish,projectPath+"/member-evaluations/"+
          encodeURIComponent(row.id)+"/publish","POST",{digest:row.digest});
        if (published && !life.signal.aborted) status.textContent=t("Member evaluation published.","הערכת המשתמש פורסמה.");
      }},field(t("I reviewed this exact evaluation receipt.","בדקתי את קבלת ההערכה הזו."),confirmed),actions(publish)));
  }

  load();
  return ()=>{ life.abort(); credentials.replaceChildren(); };
}
