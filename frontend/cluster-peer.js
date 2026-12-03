import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";
import { shareLocalRecord } from "./cluster-peer-sharing.js";

const makeKey = () => crypto.randomUUID?.() ?? Date.now()+"-"+Math.random().toString(16).slice(2);
const time = value => value ? new Date(value).toLocaleString(document.documentElement.lang) : "—";
const short = value => typeof value==="string" ? value.slice(0,12) : "—";
const empty = (en,he) => el("p",{class:"muted"},t(en,he));
const pair = (en,he,value) => [t(en,he),value];
const escapePath = value => encodeURIComponent(value);
const taskLabel = kind => kind==="evaluation" ? t("Evaluation","הערכה") : t("Model task","משימת מודל");
const statuses = {
  connected:["Connected","מחובר"], unpaired:["Invitation needed","נדרשת הזמנה"],
  pending:["Pairing pending","ההצטרפות ממתינה"], offline:["Coordinator unavailable","המתאם אינו זמין"],
  revoked:["Access revoked","הגישה בוטלה"], queued:["Queued","בתור"],
  leased:["Leased","הוקצתה"], running:["Running","בביצוע"], succeeded:["Completed","הושלמה"],
  failed:["Failed","נכשלה"], cancelled:["Cancelled","בוטלה"], blocked:["Blocked","חסומה"],
  uncertain:["Needs review","דורשת בדיקה"],
};
const statusLabel = value => Object.hasOwn(statuses,value) ? t(...statuses[value]) : String(value ?? "—");

export function clusterPeerPage(view,localProject) {
  const life = new AbortController();
  const status = el("p",{role:"status","aria-live":"polite"});
  const connection = el("div",{class:"stack"});
  const shared = el("div",{class:"stack"});
  const refresh = button(t("Refresh shared workspace","רענון הסביבה המשותפת"),refreshState);
  view.append(actions(refresh),status,connection,shared);
  const drafts=new Map();
  let chosen;
  let stateRevision=0;
  let dataRevision=0;

  function call(path,method="GET",body) {
    return api("cluster-peer/"+path,method,body,life.signal,{localErrors:true});
  }
  const projectPath = project => "projects/"+escapePath(project);

  async function refreshState() {
    if (refresh.disabled) return;
    refresh.disabled=true;
    const current=++stateRevision;
    status.textContent=t("Checking the coordinator…","בודק את המתאם…");
    try {
      const state=await call("state");
      if (life.signal.aborted || current!==stateRevision) return;
      status.textContent="";
      renderState(state);
    } catch {
      if (life.signal.aborted || current!==stateRevision) return;
      dataRevision++;
      connection.replaceChildren();
      shared.replaceChildren();
      status.textContent=t("The shared coordinator is unavailable. Local work stays separate.",
        "המתאם המשותף אינו זמין. העבודה המקומית נשארת נפרדת.");
    } finally {
      if (!life.signal.aborted) refresh.disabled=false;
    }
  }

  function joinForm(clientState) {
    const code=el("input",{type:"password",required:true,maxlength:43,pattern:"[A-Za-z0-9_\\-]{43}",autocomplete:"off",spellcheck:"false"});
    const submit=el("button",{type:"submit",class:"primary"},t("Join shared Relay","הצטרפות ל־Relay המשותפת"));
    const pairingStatus=el("p",{role:"status"});
    return el("form",{class:"form stack",onsubmit:async event=>{
      event.preventDefault();
      if (submit.disabled) return;
      submit.disabled=true;
      pairingStatus.textContent="";
      const payload={code:code.value.trim()};
      code.value="";
      try {
        await call("join","POST",payload);
      } catch {
        if (!life.signal.aborted) pairingStatus.textContent=t("The invitation could not be confirmed. Check the code or retry pairing.",
          "לא ניתן לאמת את ההזמנה. יש לבדוק את הקוד או לנסות להתחבר שוב.");
      } finally {
        payload.code="";
        if (!life.signal.aborted) submit.disabled=false;
      }
      if (life.signal.aborted) return;
      const fresh=await call("state").catch(()=>null);
      if (life.signal.aborted || !fresh || fresh.status===clientState) return;
      renderState(fresh);
    }},field(t("Invitation code","קוד הזמנה"),code),actions(submit),pairingStatus);
  }

  function syncButton() {
    return button(t("Sync pending records","סנכרון רשומות ממתינות"),async event=>{
      const control=event.currentTarget;
      if (control.disabled) return;
      control.disabled=true;
      try {
        await call("sync","POST");
        if (!life.signal.aborted) refreshState();
      } catch {
        if (!life.signal.aborted) status.textContent=t("Sync could not be confirmed. Pending records remain queued.",
          "לא התקבל אישור סנכרון. הרשומות הממתינות נשארו בתור.");
      } finally { if (!life.signal.aborted) control.disabled=false; }
    });
  }

  function renderState(state) {
    dataRevision++;
    const available=state.status==="connected";
    const waiting=["unpaired","pending","revoked"].includes(state.status);
    const permissions=state.permissions || [];
    const canStage=permissions.includes("share") && (available || state.status==="offline");
    connection.replaceChildren(panel(t("Shared coordinator","המתאם המשותף"),
      facts([pair("Connection","חיבור",statusLabel(state.status)),pair("Coordinator URL","כתובת המתאם",state.coordinator_url),
        pair("Cluster identifier","מזהה האשכול",state.cluster_id),
        ...(state.member_id ? [pair("Member","משתמש",state.member_id),pair("Worker","מחשב",state.worker_id),
          pair("Local worker","מחשב מקומי",state.worker_enabled ? t("Enabled","מופעל") : t("Disabled","כבוי")),
          pair("Pending records","רשומות ממתינות",state.pending ?? 0),pair("Sync conflicts","סתירות בסנכרון",state.conflicts ?? 0)] : [])]),
      state.status==="offline" && empty("Local work stays separate. Shared submissions require the coordinator.",
        "העבודה המקומית נשארת נפרדת. שליחת משימות משותפות מחייבת חיבור למתאם."),
      state.status==="revoked" && empty("A new invitation is required to reconnect.","נדרשת הזמנה חדשה להתחברות מחדש."),
      waiting && joinForm(state.status),available && state.pending>0 && actions(syncButton())));
    shared.replaceChildren();
    if (!available && !canStage) return;
    const projects=state.projects || [];
    if (!projects.length) {
      shared.append(empty("No shared projects are assigned to this member.","למשתמש הזה טרם הוקצו פרויקטים משותפים."));
      return;
    }
    if (!projects.includes(chosen)) chosen=projects[0];
    const select=el("select",{"aria-label":t("Shared project","פרויקט משותף")},
      projects.map(project=>el("option",{value:project,selected:project===chosen},project)));
    const content=el("div",{class:"stack"});
    const staging=el("div",{class:"stack"});
    const display=()=>{
      chosen=select.value;
      content.replaceChildren();
      staging.replaceChildren();
      if (available) openProject(chosen,content,permissions);
      if (canStage) {
        const target=chosen;
        staging.append(shareLocalRecord(localProject,target,life.signal,
          (collection,payload)=>call(projectPath(target)+"/"+collection,"POST",payload),async()=>{
            await refreshState();
            if (!life.signal.aborted) status.textContent=t("Record queued for synchronization.",
              "הרשומה נוספה לתור הסנכרון.");
          }));
      }
    };
    select.addEventListener("change",display);
    shared.append(field(t("Shared project","פרויקט משותף"),select),content,staging);
    display();
  }

  async function openProject(project, content, permissions) {
    const current=++dataRevision;
    const path=projectPath(project);
    const valid=()=>!life.signal.aborted && current===dataRevision;
    content.replaceChildren(empty("Loading shared project…","טוען את הפרויקט המשותף…"));
    try {
      const [knowledge,evaluations,tasks,workers]=await Promise.all([
        call(path+"/knowledge"),call(path+"/evaluations"),call(path+"/tasks"),call(path+"/workers"),
      ]);
      if (!valid()) return;
      content.replaceChildren(
        panel(t("Shared knowledge","ידע משותף"),...(knowledge.knowledge.length
          ? knowledge.knowledge.map(knowledgeCard) : [empty("No shared knowledge yet.","אין עדיין ידע משותף.")])),
        panel(t("Shared evaluations","הערכות משותפות"),...(evaluations.evaluations.length
          ? evaluations.evaluations.map(evaluationCard) : [empty("No published evaluations yet.","טרם פורסמו הערכות.")])),
        panel(t("Shared tasks","משימות משותפות"),...(tasks.tasks.length ? tasks.tasks.map(row=>
          taskCard(path,row,permissions,()=>openProject(project,content,permissions),valid))
          : [empty("No shared tasks yet.","אין עדיין משימות משותפות.")]),
          permissions.includes("submit") && el("details",{class:"note"},
            el("summary",{},t("Queue shared task","שליחה לתור המשותף")),
            queueForm(project,path,workers.workers,()=>openProject(project,content,permissions),valid))),
        panel(t("Project workers","מחשבי הפרויקט"),...(workers.workers.length
          ? workers.workers.map(workerCard) : [empty("No worker is assigned to this project.","אין מחשב המשויך לפרויקט הזה.")])),
      );
    } catch (error) {
      if (!valid()) return;
      content.replaceChildren(empty("Shared project data is unavailable.","נתוני הפרויקט המשותף אינם זמינים."));
      if ([409,502,503].includes(error.status) || !error.status) refreshState();
    }
  }

  function knowledgeCard(row) {
    const record=row.body || {};
    return el("details",{class:"note"},el("summary",{},record.title || row.id," · ",
      record.verification==="verified" ? t("Verified","מאומת") : record.verification==="stale" ?
        t("Stale","לא עדכני") : t("Pending review","ממתין לבדיקה")),
      record.body && el("p",{class:"break"},record.body),
      record.scope && el("p",{class:"muted"},record.scope));
  }

  function evaluationCard(row) {
    const body=row.body || {};
    const grade=row.summary || {};
    return el("details",{class:"note"},el("summary",{},body.model || t("Evaluator controls","בקרות הבודק")," · ",el("bdi",{},short(row.id))),
      facts([pair("Passed / scored","הצלחה / נבדקו",grade.scored!=null ? grade.passed+"/"+grade.scored : "—"),
        pair("Worker","מחשב",body.node),pair("Evidence","סוג ראיות",body.evidence),
        pair("Git revision","גרסת Git",short(body.revision)),pair("Completed","הושלמה",time(body.ended_at))]));
  }

  function workerCard(row) {
    const hardware=row.hardware || {};
    return el("details",{class:"note"},el("summary",{},el("bdi",{},row.id)," · ",
      !row.active ? t("Paused","מושהה") : row.available ? t("Online","מחובר") : t("Offline","מנותק")),
      facts([pair("System","מערכת",[hardware.os,hardware.arch].filter(Boolean).join(" / ") || "—"),
        pair("CPU cores","ליבות CPU",hardware.cpu_cores),pair("RAM (MiB)","זיכרון RAM (MiB)",hardware.ram_mib),
        pair("VRAM (MiB)","זיכרון VRAM (MiB)",hardware.vram_mib)]),
      row.models?.length && el("ul",{},row.models.map(model=>el("li",{},el("bdi",{},model.name)," · ",model.provider))));
  }

  function taskCard(path,row,permissions,reload,valid) {
    const output=el("div",{class:"stack","aria-live":"polite"});
    const selected=path+"/tasks/"+escapePath(row.id);
    const pending=["queued","leased","running"].includes(row.status);
    const read=button(t("Read shared result","קריאת תוצאה משותפת"),async event=>{
      const control=event.currentTarget;
      control.disabled=true;
      try {
        const item=await call(selected);
        if (!valid()) return;
        const result=item.result;
        output.replaceChildren(el("pre",{class:"break"},typeof result?.answer==="string" ? result.answer : JSON.stringify(result,null,2)));
      } catch {
        if (valid()) output.textContent=t("Shared result unavailable.","התוצאה המשותפת אינה זמינה.");
      } finally { if (valid()) control.disabled=false; }
    });
    const cancel=button(t("Cancel shared task","ביטול משימה משותפת"),async event=>{
      const control=event.currentTarget;
      control.disabled=true;
      try {
        await call(selected+"/cancel","POST");
        if (valid()) reload();
      } catch {
        if (valid()) output.textContent=t("The shared task could not be cancelled.","לא ניתן לבטל את המשימה המשותפת.");
      } finally { if (valid()) control.disabled=false; }
    });
    return el("details",{class:"note"},el("summary",{},taskLabel(row.kind)," · ",statusLabel(row.status)," · ",el("bdi",{},short(row.id))),
      facts([pair("Worker","מחשב",row.worker_id),pair("Updated","עודכן",time(row.updated_at))]),
      actions(row.status==="succeeded" && read,pending && permissions.includes("submit") && row.owned===true && cancel),output);
  }

  function queueForm(project,path,workers,reload,valid) {
    let draft=drafts.get(project);
    const kind=el("select",{"aria-label":t("Shared task type","סוג משימה משותפת")},
      ["prompt","evaluation"].map(value=>el("option",{value,selected:value===draft?.body.kind},taskLabel(value))));
    const availableModels=new Map(workers.flatMap(worker=>worker.models || [])
      .filter(model=>typeof model.digest==="string" && typeof model.name==="string")
      .map(model=>[model.digest,model.name]));
    const selected=draft?.body.requirements?.model_digest;
    if (selected && !availableModels.has(selected)) availableModels.set(selected,t("Previously selected model","המודל שנבחר קודם"));
    const automatic=el("option",{value:""});
    const model=el("select",{"aria-label":t("Shared worker model","מודל במחשב משותף")},automatic,
      [...availableModels].map(([digest,name])=>el("option",{value:digest,selected:digest===selected},
        name+" · "+short(digest.replace(/^sha256:/,"")))));
    const prompt=el("textarea",{required:true,rows:4,maxlength:12000},draft?.body.payload.prompt || "");
    const promptField=field(t("Shared prompt","בקשה משותפת"),prompt);
    const confirm=el("input",{type:"checkbox",required:true});
    const submit=el("button",{type:"submit",class:"primary"},t("Queue shared task","שליחה לתור המשותף"));
    const result=el("p",{role:"status"});
    const toggle=()=>{
      const isPrompt=kind.value==="prompt";
      promptField.hidden=!isPrompt;
      prompt.required=isPrompt;
      automatic.textContent=isPrompt ? t("Use coordinator selection","בחירה על ידי המתאם") :
        t("Evaluator controls","בקרות הבודק");
    };
    kind.addEventListener("change",toggle);
    toggle();
    return el("form",{class:"form stack",onsubmit:async event=>{
      event.preventDefault();
      if (submit.disabled) return;
      const key=JSON.stringify([kind.value,kind.value==="prompt" ? prompt.value : "quick",model.value]);
      if (draft?.key!==key) {
        const payload=kind.value==="prompt" ? {prompt:prompt.value} : {profile:"quick",family_ids:[],seed:makeKey()};
        const requirements=model.value ? {model_digest:model.value} : {};
        draft={key,body:{request_key:makeKey(),kind:kind.value,payload,requirements}};
        drafts.set(project,draft);
      }
      submit.disabled=true;
      try {
        const submitted=draft;
        await call(path+"/tasks","POST",submitted.body);
        if (drafts.get(project)===submitted) drafts.delete(project);
        if (!valid()) return;
        status.textContent=t("Shared task queued.","המשימה המשותפת הועברה לתור.");
        reload();
      } catch {
        if (valid()) result.textContent=t("Submission could not be confirmed. Retrying this input uses the same request.",
          "לא התקבל אישור לשליחה. ניסיון חוזר לאותו קלט ישתמש באותה בקשת שליחה.");
      } finally { if (valid()) submit.disabled=false; }
    }},field(t("Shared task type","סוג משימה משותפת"),kind),promptField,
    availableModels.size>0 && field(t("Shared worker model","מודל במחשב משותף"),model),
    field(t("Share this task input with eligible workers.","שיתוף הקלט של המשימה עם מחשבים מורשים."),confirm),actions(submit),result);
  }

  refreshState();
  return ()=>life.abort();
}
