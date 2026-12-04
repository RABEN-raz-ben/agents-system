import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";
import { clusterLearning } from "./cluster-learning.js";
import { shareLocalRecord } from "./cluster-peer-sharing.js";

const makeKey = () => crypto.randomUUID?.() ?? Date.now()+"-"+Math.random().toString(16).slice(2);
const time = value => value ? new Date(value).toLocaleString(document.documentElement.lang) : "—";
const short = value => typeof value==="string" ? value.slice(0,12) : "—";
const empty = (en,he) => el("p",{class:"muted"},t(en,he));
const pair = (en,he,value) => [t(en,he),value];
const escapePath = value => encodeURIComponent(value);
const kinds = {
  prompt:["Model task","משימת מודל"], workflow:["Relay workflow","תהליך עבודה של Relay"],
  evaluation:["Evaluation","הערכה"], fixture:["Control","בקרה"],
};
const taskLabel = kind => Object.hasOwn(kinds,kind) ? t(...kinds[kind]) : String(kind ?? "—");
const statuses = {
  connected:["Connected","מחובר"], unpaired:["Invitation needed","נדרשת הזמנה"],
  pending:["Pairing pending","ההצטרפות ממתינה"], offline:["Coordinator unavailable","המתאם אינו זמין"],
  revoked:["Access revoked","הגישה בוטלה"], queued:["Queued","בתור"],
  leased:["Leased","הוקצתה"], running:["Running","בביצוע"], succeeded:["Completed","הושלמה"],
  failed:["Failed","נכשלה"], cancelled:["Cancelled","בוטלה"], blocked:["Blocked","חסומה"],
  uncertain:["Needs review","דורשת בדיקה"],
};
const statusLabel = value => Object.hasOwn(statuses,value) ? t(...statuses[value]) : String(value ?? "—");
const activeTasks = new Set(["queued","leased","running"]);
const waitReasons = {
  no_eligible_worker:["No connected worker matches the task requirements.","אין מחשב מחובר שעומד בדרישות המשימה."],
  waiting_for_dependencies:["Waiting for prerequisite tasks.","ממתינה למשימות מקדימות."],
  retry_backoff:["Waiting before the next attempt.","ממתין לפני הניסיון הבא."],
};
const progressStages = {
  planned:["Plan ready","התכנון הושלם"], working:["Executing plan","התוכנית בביצוע"],
  finishing:["Preparing result","מכין תוצאה"], running:["Running locally","מתבצעת במחשב המקומי"],
};
const selectionKey = project => "projects/"+escapePath(project);

export function clusterPeerPage(view,localProject,{hosted=false,admin=false}={}) {
  const life = new AbortController();
  const status = el("p",{role:"status","aria-live":"polite"});
  const connection = el("div",{class:"stack"});
  const shared = el("div",{class:"stack"});
  const refresh = button(t("Refresh shared workspace","רענון הסביבה המשותפת"),refreshState);
  view.append(actions(refresh),status,connection,shared);
  const drafts=new Map();
  const unsent=new Map();
  let chosen;
  let stateRevision=0;
  let dataRevision=0;
  let stopPolling;
  let projectReads=Promise.resolve();

  function call(path,method="GET",body) {
    const prefix=hosted ? admin ? "cluster/" : "cluster/member/" : "cluster-peer/";
    const request=async endpoint=>{
      try {
        return await api(endpoint,method,body,life.signal,{localErrors:true});
      } catch (error) {
        if (!hosted || method!=="GET" || error.status!==503 || life.signal.aborted) throw error;
        return api(endpoint,method,body,life.signal,{localErrors:true});
      }
    };
    if (hosted && path==="state") {
      return admin ? request("projects").then(projects=>({
        status:"connected",projects:projects.map(row=>row.id), permissions:["read","submit"],
      })) : request(prefix+path).then(state=>({...state,status:"connected"}));
    }
    return request(prefix+path);
  }

  function refreshRestrictedState() {
    stopPolling?.();
    dataRevision++;
    chosen=undefined;
    shared.replaceChildren();
    refreshState();
  }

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
    } catch (error) {
      if (life.signal.aborted || current!==stateRevision) return;
      if (hosted && chosen && (error.status===503 || !error.status)) {
        status.textContent=t("The shared workspace could not refresh. Existing results remain visible.",
          "רענון הסביבה המשותפת נכשל. תוצאות שכבר נטענו נשארו זמינות.");
        return;
      }
      stopPolling?.();
      dataRevision++;
      connection.replaceChildren();
      shared.replaceChildren();
      status.textContent=hosted && error.status===403 ? t("Shared workspace access was denied.","הגישה לסביבה המשותפת נדחתה.") :
        hosted ? t("The shared coordinator is unavailable.","המתאם המשותף אינו זמין.") :
        t("The shared coordinator is unavailable. Local work stays separate.",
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
    stopPolling?.();
    dataRevision++;
    const available=state.status==="connected";
    const waiting=["unpaired","pending","revoked"].includes(state.status);
    const permissions=state.permissions || [];
    const canStage=!hosted && permissions.includes("share") && (available || state.status==="offline");
    connection.replaceChildren(!hosted ? panel(t("Shared coordinator","המתאם המשותף"),
      facts([pair("Connection","חיבור",statusLabel(state.status)),pair("Coordinator URL","כתובת המתאם",state.coordinator_url),
        pair("Cluster identifier","מזהה האשכול",state.cluster_id),
        ...(state.member_id ? [pair("Member","משתמש",state.member_id),pair("Worker","מחשב",state.worker_id),
          pair("Local worker","מחשב מקומי",state.worker_enabled ? t("Enabled","מופעל") : t("Disabled","כבוי")),
          pair("Pending records","רשומות ממתינות",state.pending ?? 0),pair("Sync conflicts","סתירות בסנכרון",state.conflicts ?? 0)] : [])]),
      state.status==="offline" && empty("Local work stays separate. Shared submissions require the coordinator.",
        "העבודה המקומית נשארת נפרדת. שליחת משימות משותפות מחייבת חיבור למתאם."),
      state.status==="revoked" && empty("A new invitation is required to reconnect.","נדרשת הזמנה חדשה להתחברות מחדש."),
      waiting && joinForm(state.status),available && state.pending>0 && actions(syncButton())) :
      state.user_id ? el("p",{class:"muted"},t("Signed in as","כניסה בתור")," ",el("bdi",{},state.user_id)) : "");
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
          (collection,payload)=>call(selectionKey(target)+"/"+collection,"POST",payload),async()=>{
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
    stopPolling?.();
    const current=++dataRevision;
    const path=selectionKey(project);
    const valid=()=>!life.signal.aborted && current===dataRevision;
    const learningLife = hosted && admin ? new AbortController() : null;
    const learning = learningLife && clusterLearning(path, learningLife.signal, {quick:true});
    const work = el("div",{class:"stack"}, empty("Loading shared project…","טוען את הפרויקט המשותף…"));
    content.replaceChildren(...(learning ? [learning.section, work] : [work]));
    const stopLearning = () => learningLife?.abort();
    stopPolling = stopLearning;
    try {
      // Switching projects can queue another set of reads while the coordinator's
      // previous requests still hold its bounded connection pool.
      await projectReads;
      if (!valid()) return;
      const reads=[call(path+"/knowledge"),call(path+"/evaluations"),call(path+"/tasks"),call(path+"/workers")];
      projectReads=Promise.allSettled(reads);
      const [knowledge,evaluations,tasks,workers]=await Promise.all(reads);
      if (!valid()) return;
      const knowledgePanel=panel(t("Shared knowledge","ידע משותף"),...(knowledge.knowledge.length
          ? knowledge.knowledge.map(knowledgeCard) : [empty("No shared knowledge yet.","אין עדיין ידע משותף.")])),
        evaluationPanel=panel(t("Shared evaluations","הערכות משותפות"),...(evaluations.evaluations.length
          ? evaluations.evaluations.map(evaluationCard) : [empty("No published evaluations yet.","טרם פורסמו הערכות.")])),
        workerPanel=panel(t("Project workers","מחשבי הפרויקט"),...(workers.workers.length
          ? workers.workers.map(workerCard) : [empty("No worker is assigned to this project.","אין מחשב המשויך לפרויקט הזה.")]));
      if (hosted) {
        if (evaluations.evaluations.length>1) evaluationPanel.append(evaluationComparison(path,evaluations.evaluations,valid));
        const taskList=el("div",{class:"stack"});
        const pollStatus=el("p",{class:"muted",role:"status",hidden:true});
        const polling=taskPolling(path,tasks.tasks,permissions,taskList,pollStatus,valid);
        stopPolling=() => { stopLearning(); polling.stop(); };
        const sendTask = permissions.includes("submit") && panel(t("Send a task","שליחת משימה"),
          queueForm(project,path,workers.workers,polling.refresh,valid));
        const taskQueue = panel(t("Task queue and results","תור משימות ותוצאות"),pollStatus,taskList);
        if (learning) {
          work.replaceChildren(el("details",{class:"panel shared-task-tools"},
            el("summary",{},t("Shared tasks and results","משימות משותפות ותוצאות")),
            el("div",{class:"stack"},sendTask,taskQueue,workerPanel,knowledgePanel,evaluationPanel)));
        } else {
          work.replaceChildren(...(sendTask ? [sendTask] : []),taskQueue,workerPanel,knowledgePanel,evaluationPanel);
        }
      } else {
        const reload=()=>openProject(project,content,permissions);
        work.replaceChildren(knowledgePanel,evaluationPanel,
          panel(t("Shared tasks","משימות משותפות"),...(tasks.tasks.length ? tasks.tasks.map(row=>
            taskCard(path,row,permissions,reload,valid))
            : [empty("No shared tasks yet.","אין עדיין משימות משותפות.")]),
            permissions.includes("submit") && el("details",{class:"note"},
              el("summary",{},t("Queue shared task","שליחה לתור המשותף")),
              queueForm(project,path,workers.workers,reload,valid))),
          workerPanel);
      }
    } catch (error) {
      if (!valid()) return;
      work.replaceChildren(empty("Shared project data is unavailable.","נתוני הפרויקט המשותף אינם זמינים."));
      if (!hosted && ([409,502,503].includes(error.status) || !error.status)) refreshState();
    } finally {
      if (valid()) learning?.refresh(true);
    }
  }

  function taskPolling(path,initial,permissions,list,notice,valid) {
    let rows=initial;
    let timer;
    let loading=false;
    let rerun=false;
    const cards=new Map();
    const idle=empty("No shared tasks yet.","אין עדיין משימות משותפות.");
    const interval=()=>rows.some(row=>row.status==="leased" || row.status==="running") ? 4500 :
      rows.some(row=>row.status==="queued") ? 9000 : 45000;
    function schedule() {
      clearTimeout(timer);
      if (valid() && !document.hidden) timer=setTimeout(refresh,notice.hidden ? interval() : 45000);
    }
    function renderTasks() {
      const visible=new Set(rows.map(row=>row.id));
      for (const [id,card] of cards) {
        if (!visible.has(id)) {
          card.node.remove();
          cards.delete(id);
        }
      }
      if (!rows.length && !idle.isConnected) list.append(idle);
      if (rows.length) idle.remove();
      let next=list.firstElementChild;
      for (const row of rows) {
        const record=cards.get(row.id);
        const snapshot=JSON.stringify(row);
        let node=record?.node;
        if (record?.snapshot!==snapshot) {
          const replacement=taskCard(path,row,permissions,refresh,valid);
          if (node) {
            replacement.open=node.open;
            const focus=node.contains(document.activeElement);
            if (next===node) next=replacement;
            node.replaceWith(replacement);
            if (focus) replacement.querySelector("summary").focus({preventScroll:true});
          }
          node=replacement;
          cards.set(row.id,{node,snapshot});
        }
        if (node!==next) list.insertBefore(node,next);
        next=node.nextElementSibling;
      }
    }
    async function refresh() {
      if (!valid() || document.hidden) return;
      if (loading) {
        rerun=true;
        return;
      }
      loading=true;
      try {
        const response=await call(path+"/tasks");
        if (!valid()) return;
        rows=response.tasks;
        renderTasks();
        notice.hidden=true;
      } catch (error) {
        if (valid() && error.status===403) {
          refreshRestrictedState();
          return;
        }
        if (valid()) {
          notice.hidden=false;
          notice.textContent=t("Live updates are paused. Last known results remain visible.",
            "העדכונים החיים מושהים. מצב המשימות האחרון נשאר מוצג.");
        }
      } finally {
        loading=false;
        if (rerun && valid()) {
          rerun=false;
          refresh();
        } else schedule();
      }
    }
    const visibility=()=>document.hidden ? clearTimeout(timer) : refresh();
    document.addEventListener("visibilitychange",visibility);
    renderTasks();
    schedule();
    return {refresh,stop:()=>{
      clearTimeout(timer);
      document.removeEventListener("visibilitychange",visibility);
    }};
  }

  function knowledgeCard(row) {
    const record=row.body || {};
    return el("details",{class:"note"},el("summary",{},record.title || row.id," · ",
      record.verification==="verified" ? t("Verified","מאומת") : record.verification==="stale" ?
        t("Stale","לא עדכני") : t("Pending review","ממתין לבדיקה")),
      record.body && el("p",{class:"break"},record.body),
      record.scope && el("p",{class:"muted"},record.scope));
  }

  const strategyLabels = () => ({
    model: t("Direct model", "מודל ישיר"),
    direct: t("Direct response", "תשובה ישירה"),
    single_agent: t("One dynamic agent", "סוכן דינמי אחד"),
    specialist: t("Specialist", "סוכן מתמחה"),
    multi_agent: t("Multi-agent", "ריבוי סוכנים"),
    workflow: t("Fixed workflow", "תהליך קבוע"),
    dynamic: t("Adaptive workflow", "תהליך אדפטיבי"),
  });

  function strategyDetails(strategy) {
    if (!strategy) return [];
    const limits = strategy.settings;
    return [
      pair("Strategy", "אסטרטגיה", strategyLabels()[strategy.mode]),
      ...(limits ? [
        pair("Agent limit", "מגבלת סוכנים", limits.max_agents),
        pair("Parallel limit", "מגבלת מקביליות", limits.max_parallel),
        pair("Replan limit", "מגבלת תכנון מחדש", limits.max_replans),
        pair("Independent review", "ביקורת עצמאית", limits.independent_review ? t("Enabled", "פעילה") : t("Disabled", "כבויה")),
      ] : []),
    ];
  }

  function evaluationCard(row) {
    const body=row.body || {};
    const grade=row.summary || {};
    return el("details",{class:"note"},el("summary",{},body.model || t("Evaluator controls","בקרות הבודק")," · ",el("bdi",{},short(row.id))),
      facts([...strategyDetails(body.strategy),pair("Passed / scored","הצלחה / נבדקו",grade.scored!=null ? grade.passed+"/"+grade.scored : "—"),
        pair("Worker","מחשב",body.node),pair("Evidence","סוג ראיות",body.evidence),
        pair("Git revision","גרסת Git",short(body.revision)),pair("Completed","הושלמה",time(body.ended_at))]));
  }

  function evaluationComparison(path,rows,valid) {
    const chooser=selected=>el("select",{},rows.map((row,i)=>el("option",{value:row.id,selected:i===selected},
      [strategyLabels()[row.body?.strategy?.mode],row.body?.model || t("Evaluator controls","בקרות הבודק"),row.body?.node,short(row.id)].filter(Boolean).join(" · "))));
    const before=chooser(1);
    const after=chooser(0);
    const status=el("div",{class:"stack",role:"status"});
    const resultBox=(name,row)=>panel(name,facts([
      ...strategyDetails(row.strategy),
      pair("Passed / scored","הצלחה / נבדקו",row.passed+"/"+row.scored),
      pair("Model","מודל",row.model),pair("Worker","מחשב",row.node),
      pair("Git revision","גרסת Git",short(row.revision)),
      pair("Model calls","קריאות למודל",row.calls),
      pair("Total tokens","סה״כ טוקנים",row.tokens),
      pair("Time (ms)","זמן (מ״ש)",row.wall_ms),
      pair("Observed modes","מצבי ביצוע בפועל",Object.entries(row.observed_modes || {})
        .map(([mode,count])=>(strategyLabels()[mode] || mode)+" ("+count+")").join(", ")),
    ]));
    const submit=el("button",{type:"submit"},t("Compare evaluations","השוואת הערכות"));
    return el("details",{class:"note"},
      el("summary",{},t("Compare evaluations","השוואת הערכות")),
      el("form",{class:"form stack",onsubmit:async event=>{
        event.preventDefault();
        if (submit.disabled || !valid()) return;
        if (before.value===after.value) {
          status.textContent=t("Choose two different evaluations.","יש לבחור שתי הערכות שונות.");
          return;
        }
        submit.disabled=true;
        try {
          const query=new URLSearchParams({before:before.value,after:after.value});
          const result=await call(path+"/evaluations/compare?"+query);
          if (!valid()) return;
          status.replaceChildren(el("div",{class:"schedule-dashboard"},
            resultBox(t("Baseline","בסיס להשוואה"),result.before),resultBox(t("Candidate","מועמדת"),result.after)),
            result.comparison==="strategy_aggregate" && result.same_conditions ? el("p",{class:"muted"},
              t("Matching model, worker, revision and evaluation conditions", "אותם מודל, מחשב, גרסה ותנאי הערכה")) : "",
            result.comparison==="strategy_aggregate" && result.same_coverage===false ? el("p",{class:"muted"},
              t("Different scoring coverage", "כיסוי דירוג שונה")) : "",
            result.different_conditions?.length ? el("p",{class:"muted"},
              t("Different run conditions","תנאי הרצה שונים")," · ",result.different_conditions.join(", ")) : "");
        } catch (error) {
          if (!valid()) return;
          status.textContent=error.status===409 ? t("These evaluations use different cohorts or scoring conditions.",
            "ההערכות האלה משתמשות בקבוצות מבחנים או בתנאי דירוג שונים.") :
            t("Evaluation comparison could not be loaded.","לא ניתן היה לטעון את השוואת ההערכות.");
        } finally { if (valid()) submit.disabled=false; }
      }},field(t("Baseline","בסיס להשוואה"),before),field(t("Candidate","מועמדת"),after),actions(submit),status));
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
    const pending=activeTasks.has(row.status);
    const read=button(t("Read shared result","קריאת תוצאה משותפת"),async event=>{
      const control=event.currentTarget;
      control.disabled=true;
      try {
        const item=await call(selected);
        if (!valid()) return;
        const result=item.result;
        const answer=result?.answer ?? result?.text;
        output.replaceChildren(el("pre",{class:"break shared-result",dir:"auto"},typeof answer==="string" ? answer : JSON.stringify(result,null,2)));
        if (result?.execution) output.append(facts([
            pair("Execution strategy","אסטרטגיית ביצוע",strategyLabels()[result.execution.mode]),
            pair("Requested strategy","אסטרטגיה שנבחרה",strategyLabels()[result.execution.requested_mode]),
            pair("Steps","שלבים",result.execution.nodes),
            pair("Dynamic agents","סוכנים דינמיים",result.execution.agents),
            pair("Plan revisions","שינויי תוכנית",result.execution.revision),
            pair("Failed steps","שלבים שנכשלו",result.execution.failed_nodes),
            pair("Skipped steps","שלבים שדולגו",result.execution.skipped_nodes),
            pair("Model calls","קריאות למודל",result.usage?.calls),
            pair("Total tokens","סה״כ טוקנים",result.usage?.total_tokens),
            pair("Time (ms)","זמן (מ״ש)",result.usage?.elapsed_ms),
        ]));
      } catch (error) {
        if (!valid()) return;
        if (hosted && error.status===403) refreshRestrictedState();
        else output.textContent=t("Shared result unavailable.","התוצאה המשותפת אינה זמינה.");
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
    const waiting=Object.hasOwn(waitReasons,row.waiting_reason) ? waitReasons[row.waiting_reason] : null;
    const phase=Object.hasOwn(progressStages,row.progress) ? progressStages[row.progress] : null;
    return el("details",{class:"note","data-task":row.id},
      el("summary",{},taskLabel(row.kind)," · ",hosted && phase ? t(...phase) : statusLabel(row.status)," · ",el("bdi",{},short(row.id))),
      row.status==="queued" && hosted && el("p",{class:"muted"},waiting ? t(...waiting) :
        t("Waiting for an authorized worker to claim the task.","ממתינה עד שמחשב מורשה יקבל אותה לביצוע.")),
      facts([pair("Worker","מחשב",row.worker_id),...(hosted ? [
        pair("Model","מודל",row.model),pair("Attempt","ניסיון",row.attempt),
        ...(phase ? [pair("Progress","התקדמות",t(...phase))] : []),
        ...(row.execution_progress ? [
          pair("Settled steps","שלבים שהסתיימו",row.execution_progress.completed_nodes+"/"+row.execution_progress.nodes),
          pair("Plan revisions","שינויי תוכנית",row.execution_progress.revision),
        ] : []),
        ...(row.error ? [pair("Status code","קוד מצב",row.error)] : []),
      ] : []),pair("Updated","עודכן",time(row.updated_at))]),
      actions(row.status==="succeeded" && read,
        pending && permissions.includes("submit") && (row.owned===true || hosted && admin) && cancel),output);
  }

  function queueForm(project,path,workers,reload,valid) {
    let draft=drafts.get(project);
    const formState=unsent.get(project) || {
      kind:draft?.body.kind,mode:draft?.body.payload.mode,profile:draft?.body.payload.profile,seed:draft?.seed,
      prompt:draft?.body.payload.prompt,worker:draft?.body.requirements?.worker_id,model:draft?.body.requirements?.model_digest,
      memory:draft?.body.payload.memory_query, experiment:draft?.body.payload.strategy?.mode,
      budget:draft?.body.max_tokens, timeout:draft?.body.timeout_seconds,
      maxAgents:draft?.body.payload.strategy?.settings?.max_agents,
      maxParallel:draft?.body.payload.strategy?.settings?.max_parallel,
      maxReplans:draft?.body.payload.strategy?.settings?.max_replans,
      independentReview:draft?.body.payload.strategy?.settings?.independent_review,
    };
    const kind=el("select",{"aria-label":t("Shared task type","סוג משימה משותפת")},
      (hosted ? ["prompt","workflow","evaluation"] : ["prompt","evaluation"])
        .map(value=>el("option",{value,selected:value===formState.kind},taskLabel(value))));
    const previousWorker=formState.worker;
    const worker=el("select",{"aria-label":t("Target worker","מחשב לביצוע")},
      el("option",{value:""},t("Any eligible worker","כל מחשב מתאים")),
      workers.map(row=>el("option",{value:row.id},row.id+" · "+
        (!row.active ? t("Paused","מושהה") : row.available ? t("Online","מחובר") : t("Offline","מנותק")))),
      previousWorker && !workers.some(row=>row.id===previousWorker) && el("option",{value:previousWorker},previousWorker));
    worker.value=previousWorker || "";
    const model=el("select",{"aria-label":t("Shared worker model","מודל במחשב משותף")});
    const modelField=field(t("Shared worker model","מודל במחשב משותף"),model);
    const mode=el("select",{},[
      ["direct",t("Direct","ישירה")],
      ["specialist",t("Specialist","סוכן מתמחה")],
      ["multi_agent",t("Multi-Agent","ריבוי סוכנים")],
      ["dynamic",strategyLabels().dynamic],
    ].map(([value,label])=>el("option",{value,selected:value===formState.mode},label)));
    const modeField=field(t("Execution strategy","אסטרטגיית ביצוע"),mode);
    const experiment = el("select",{},[
      el("option",{value:""},t("Standard evaluation","הערכה רגילה")),
      ...Object.entries(strategyLabels()).map(([value,label])=>
        el("option",{value,selected:value===formState.experiment},label)),
    ]);
    const experimentField = field(t("Evaluation strategy","אסטרטגיה להערכה"),experiment);
    const number = (value, min, max) => el("input",{type:"number",min,max,step:1,value,required:true});
    const agents = number(formState.maxAgents ?? 3,1,4);
    const parallel = number(formState.maxParallel ?? 2,1,4);
    const replans = number(formState.maxReplans ?? 1,0,1);
    const review = el("input",{type:"checkbox",checked:formState.independentReview ?? true});
    const strategyControls = el("div",{class:"stack"},
      field(t("Agent limit","מגבלת סוכנים"),agents),
      field(t("Parallel limit","מגבלת מקביליות"),parallel),
      field(t("Replan limit","מגבלת תכנון מחדש"),replans),
      el("label",{class:"shared-task-consent"},review,t("Independent review","ביקורת עצמאית")));
    const experimentEnabled = () => hosted && admin && kind.value==="evaluation" && Boolean(experiment.value);
    const budget = number(formState.budget ?? 12000,1,96000);
    const timeout = number(formState.timeout ?? 120,5,900);
    const budgetFields = el("div",{class:"stack"},
      field(t("Token budget","תקציב טוקנים"),budget),field(t("Time limit (seconds)","מגבלת זמן בשניות"),timeout));
    const budgetEnabled = () => hosted && (experimentEnabled() || (kind.value==="workflow" && mode.value==="dynamic"));
    const updateBudget = () => {
      budgetFields.hidden=!budgetEnabled();
      budget.disabled=timeout.disabled=budgetFields.hidden;
      budget.max=workers.find(row=>row.id===worker.value)?.max_tokens || 96000;
    };
    const profile=el("select",{},[
      ["quick",t("Quick","מהירה")],
      ...(admin && hosted ? [
        ["standard",t("Standard","רגילה")],["deep",t("Deep","מעמיקה")],["release",t("Release","גרסת שחרור")],
      ] : []),
    ].map(([value,label])=>el("option",{value,selected:value===formState.profile},label)));
    const profileField=field(t("Evaluation profile","פרופיל הערכה"),profile);
    const seed=el("input",{maxlength:64,dir:"ltr",pattern:"[A-Za-z0-9_\\-]{1,64}",autocomplete:"off",spellcheck:"false",
      value:formState.seed || "",placeholder:t("Generated when left blank","נוצר אוטומטית אם ריק")});
    const seedField=field(t("Evaluation seed","Seed להערכה"),seed);
    const prompt=el("textarea",{required:true,rows:4,maxlength:12000,dir:"auto"},formState.prompt || "");
    const promptField=field(hosted ? t("Task instructions","הוראות למשימה") : t("Shared prompt","בקשה משותפת"),prompt);
    const memory=el("input",{maxlength:480,dir:"auto",autocomplete:"off",value:formState.memory || ""});
    const memoryField=field(t("Search verified project knowledge (optional)","חיפוש בידע המאומת של הפרויקט (רשות)"),memory);
    const confirm=el("input",{type:"checkbox",required:true});
    const consent=t("Share this task input with eligible workers.","שיתוף הקלט של המשימה עם מחשבים מורשים.");
    const submit=el("button",{type:"submit",class:"primary"},t("Queue shared task","שליחה לתור המשותף"));
    const result=el("p",{role:"status"});
    function updateModels(previous=model.value,{retain=false}={}) {
      const allowed=workers.filter(row=>(!worker.value || row.id===worker.value) &&
        (kind.value!=="workflow" || row.hardware?.workflow_modes?.includes(mode.value)) &&
        (!experimentEnabled() || row.hardware?.strategy_evaluation===true));
      const models=new Map(allowed.flatMap(row=>row.models || [])
        .filter(item=>typeof item.digest==="string" && typeof item.name==="string")
        .map(item=>[item.digest,item.name]));
      if (previous && retain && !models.has(previous)) models.set(previous,t("Previously selected model","המודל שנבחר קודם"));
      const automatic=kind.value==="evaluation" ? t("Evaluator controls","בקרות הבודק") :
        t("Use coordinator selection","בחירה על ידי המתאם");
      model.replaceChildren(el("option",{value:""},automatic),
        ...[...models].map(([digest,name])=>el("option",{value:digest},
          name+" · "+short(digest.replace(/^sha256:/,"")))));
      model.value=models.has(previous) ? previous : "";
      modelField.hidden=models.size===0;
    }
    const toggle=()=>{
      const isEvaluation=kind.value==="evaluation";
      promptField.hidden=isEvaluation;
      prompt.required=!isEvaluation;
      memoryField.hidden=isEvaluation;
      modeField.hidden=kind.value!=="workflow";
      profileField.hidden=!isEvaluation;
      seedField.hidden=!isEvaluation;
      seed.disabled=!isEvaluation;
      experimentField.hidden=!isEvaluation;
      strategyControls.hidden=!(experimentEnabled() && experiment.value==="dynamic");
      for (const control of [agents,parallel,replans,review]) control.disabled=strategyControls.hidden;
      updateBudget();
      updateModels();
    };
    kind.addEventListener("change",toggle);
    kind.addEventListener("change",rememberForm);
    worker.addEventListener("change",()=>{updateBudget();updateModels();rememberForm();});
    mode.addEventListener("change",()=>{updateBudget();updateModels();rememberForm();});
    experiment.addEventListener("change",()=>{toggle();rememberForm();});
    toggle();
    updateModels(formState.model,{retain:true});
    function rememberForm() {
      if (!hosted) return;
      unsent.set(project,{kind:kind.value,mode:mode.value,profile:profile.value,seed:seed.value,
        prompt:prompt.value,worker:worker.value,model:model.value,memory:memory.value,
        experiment:experiment.value,maxAgents:agents.value,maxParallel:parallel.value,maxReplans:replans.value,
        independentReview:review.checked,budget:budget.value,timeout:timeout.value});
    }
    return el("form",{class:"form stack",oninput:rememberForm,onsubmit:async event=>{
      event.preventDefault();
      if (submit.disabled) return;
      const payload=kind.value==="evaluation" ? {profile:profile.value,family_ids:[]} : {
        prompt:prompt.value.trim(),...(kind.value==="workflow" && {mode:mode.value}),
        ...(hosted && memory.value.trim() && {memory_query:memory.value.trim()}),
      };
      if (typeof payload.prompt==="string" && !payload.prompt) {
        result.textContent=t("Enter instructions for this task.","יש להזין הוראות למשימה.");
        prompt.focus();
        return;
      }
      const requirements={...(model.value && {model_digest:model.value}),...(worker.value && {worker_id:worker.value})};
      if (experimentEnabled()) {
        const selectedWorker=workers.find(row=>row.id===worker.value && row.hardware?.strategy_evaluation===true);
        const selectedModel=selectedWorker?.models?.find(item=>item.digest===model.value);
        if (!selectedModel || !selectedWorker.revision || !seed.value) {
          result.textContent=t("Select an evaluator computer, its model and a cohort seed.",
            "יש לבחור מחשב הערכה, את המודל המותקן בו ומזהה לקבוצת המבחנים.");
          return;
        }
        if (experiment.value==="dynamic" && Number(parallel.value)>Number(agents.value)) {
          result.textContent=t("The parallel limit cannot exceed the agent limit.",
            "מגבלת המקביליות לא יכולה להיות גדולה ממספר הסוכנים.");
          parallel.focus();
          return;
        }
        payload.strategy={version:1,mode:experiment.value,settings:experiment.value==="dynamic" ? {
          max_agents:Number(agents.value),max_parallel:Number(parallel.value),max_replans:Number(replans.value),
          independent_review:review.checked,
        } : null};
        requirements.model_name=selectedModel.name;
        requirements.revision=selectedWorker.revision;
      }
      const chosenSeed=hosted && kind.value==="evaluation" ? seed.value : "";
      const limits=budgetEnabled() ? {max_tokens:Number(budget.value),timeout_seconds:Number(timeout.value)} : {};
      // An interrupted hosted model call may have run before its worker lost the lease.
      if (hosted) limits.max_attempts=1;
      const key=JSON.stringify([kind.value,payload,requirements,chosenSeed,limits]);
      if (draft?.key!==key) {
        if (kind.value==="evaluation") payload.seed=chosenSeed || makeKey();
        draft={key,seed:chosenSeed,body:{request_key:makeKey(),kind:kind.value,payload,requirements,...limits}};
        drafts.set(project,draft);
      }
      submit.disabled=true;
      result.textContent="";
      try {
        const submitted=draft;
        await call(path+"/tasks","POST",submitted.body);
        if (drafts.get(project)===submitted) drafts.delete(project);
        draft=undefined;
        if (!valid()) return;
        prompt.value="";
        memory.value="";
        confirm.checked=false;
        rememberForm();
        result.textContent=t("Shared task queued.","המשימה המשותפת הועברה לתור.");
        if (!hosted) status.textContent=result.textContent;
        reload();
      } catch (error) {
        if (!valid()) return;
        result.textContent=error.status===403 ? t("This account cannot submit a task to this project.",
          "לחשבון זה אין הרשאה לשלוח משימה לפרויקט.") :
          error.status===400 || error.status===422 ? t("The coordinator rejected the task settings.",
            "המתאם דחה את הגדרות המשימה.") :
            t("Submission could not be confirmed. Retrying this input uses the same request.",
              "לא התקבל אישור לשליחה. ניסיון חוזר לאותו קלט ישתמש באותה בקשת שליחה.");
      } finally { if (valid()) submit.disabled=false; }
    }},field(t("Shared task type","סוג משימה משותפת"),kind),promptField,modeField,hosted && memoryField,
    hosted && [profileField,seedField,field(t("Target worker","מחשב לביצוע"),worker)],
    hosted && admin && [experimentField,strategyControls],hosted && budgetFields,modelField,
    hosted ? el("label",{class:"shared-task-consent"},confirm,consent) : field(consent,confirm),actions(submit),result);
  }

  refreshState();
  return ()=>{life.abort();stopPolling?.();};
}
