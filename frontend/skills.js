import { reportError } from "./error-report.js";
import { actions, button, el, facts, field, panel } from "./dom.js";
import { api, t } from "./app.js";

const json = value => JSON.stringify(value, null, 2);
const report = value => el("pre", { class:"report schedule-json", dir:"ltr" }, json(value));
const scopeName = scope => scope === "global" ? t("Global · all projects", "כללי · כל הפרויקטים") : t("Project", "פרויקט");
const sample = () => ({
  schema_version:1, title:t("Project brief","תקציר הפרויקט"),
  description:t("Summarize this project","סיכום הפרויקט הנוכחי"),
  instructions:t("Read local project metadata.","קריאת המידע המקומי של הפרויקט."), triggers:["project brief","תקציר הפרויקט"],
  inputs:{}, steps:[{action:"project.summary",arguments:{}}],
  tests:[{inputs:{},expect:[{step:0,field:"project",equals:"skill-fixture"}]}],
});

export function skillsPage(view, {session, project}) {
  if (session.role === "viewer") {
    view.append(el("p",{},t("Skill access requires an operator key.", "לגישה למיומנויות נדרש מפתח מפעיל.")));
    return;
  }
  const page = new AbortController(), admin = session.role === "admin";
  const base = "projects/" + encodeURIComponent(project) + "/skills";
  const call = (path="", method="GET", body) => api(base + path,method,body,page.signal);
  const pathFor = (scope, slug) => "/" + encodeURIComponent(scope) + "/" + encodeURIComponent(slug);
  const catalog = el("div",{class:"stack"}), details = el("div",{class:"stack"}), editor = el("div",{});
  const body = el("fieldset",{class:"skill-controls"});
  const notice = el("p",{role:"status"}), matches = el("div",{class:"stack"}), metadata = el("div",{});
  const query = el("input",{type:"search",dir:"auto",required:true,maxlength:500});
  let busy = false;
  function run(fn) {
    return async event => {
      event?.preventDefault();
      if (busy || page.signal.aborted) return;
      busy = true; body.disabled = true;
      notice.textContent = "";
      try { await fn(); }
      catch (error) { if (!page.signal.aborted) { reportError(error, "Skill action"); notice.textContent = error.message; } }
      finally { busy = false; body.disabled = false; }
    };
  }
  const control = (label, fn, cls) => button(label,run(fn),cls);
  const submit = text => el("button",{type:"submit",class:"primary"},text);
  const titleFor = row => row.definition?.title || row.title || row.slug;
  const versionTitle = n => t("Version","גרסה") + " " + n;
  const keyField = () => el("input",{required:true,dir:"ltr",maxlength:48,autocomplete:"off"});
  const definitionLabel = t("Skill definition (JSON)","הגדרת המיומנות (JSON)");
  function inspect(row, version) {
    return call(pathFor(row.scope,row.slug)+(version ? "?version="+version : "")).then(render);
  }
  function links(rows) {
    if (!rows.length) return el("p",{class:"muted"},t("No skills found.", "לא נמצאו מיומנויות."));
    return el("ul",{class:"skill-list"},rows.map(row=>el("li",{},
      el("button",{type:"button",class:"skill-row","aria-label":titleFor(row),onclick:run(async()=>{
        await inspect(row,row.version);
        details.querySelector("h2")?.focus();
      })},
        el("strong",{dir:"auto"},titleFor(row)),
        el("small",{},scopeName(row.scope)," · ",el("bdi",{},row.slug)," · ",versionTitle(row.version))))));
  }
  async function refresh() {
    const [data, recent] = await Promise.all([call(), admin ? call("/receipts?limit=20") : null]);
    if (recent) receiptOptions(recent.items);
    catalog.replaceChildren(links(data.items));
    metadata.replaceChildren(el("details",{},el("summary",{},t("Registered actions and limits","פעולות רשומות ומגבלות")),
      report(data.capabilities)));
  }
  function draft(state) {
    const slug = keyField();
    slug.value = state?.slug ?? ""; slug.readOnly = !!state;
    const scope = el("select",{},["project","global"].map(s=>el("option",{value:s},scopeName(s))));
    scope.value = state?.scope ?? "project"; scope.disabled = !!state;
    const definition = el("textarea",{rows:14,dir:"ltr",required:true,maxlength:32768});
    definition.value = json(state?.definition ?? sample());
    editor.replaceChildren(panel(state ? t("New skill version","גרסה חדשה למיומנות") : t("New skill","מיומנות חדשה"),
      el("form",{class:"form",onsubmit:run(async()=>{
        const result = await call(pathFor(scope.value,slug.value.trim())+"/draft","POST",{
          expected_generation:state?.generation ?? 0,definition:JSON.parse(definition.value),
        });
        editor.replaceChildren(); matches.replaceChildren(); await refresh(); await inspect(result,result.version);
      })},field(t("Scope","תחום"),scope),field(t("Skill ID","מזהה מיומנות"),slug),field(definitionLabel,definition),
      actions(submit(t("Save draft","שמירת טיוטה")),control(t("Cancel","ביטול"),()=>editor.replaceChildren())))));
  }
  function render(state) {
    editor.replaceChildren();
    const {scope,slug,version,generation,active_version,definition,history} = state;
    const path = pathFor(scope,slug);
    const active = active_version === version;
    const controls = el("div",{class:"actions"}), confirmation = el("div",{}), result = el("div",{});
    const selector = el("select",{onchange:run(()=>inspect(state,Number(selector.value)))},
      history.map(row=>el("option",{value:row.version},versionTitle(row.version))));
    selector.value = String(version);
    const lifecycle = {
      validate:t("Validate definition","בדיקת ההגדרה"),test:t("Test version","הרצת בדיקות לגרסה"),
      enable:t("Enable version","הפעלת הגרסה"),disable:t("Disable skill","השבתת המיומנות"),
      rollback:t("Roll back to this version","חזרה לגרסה זו"),
    };
    async function change(op) {
      await call(path+"/"+op,"POST",{version,expected_generation:generation});
      matches.replaceChildren(); await refresh(); await inspect(state,version);
    }
    function review(op) {
      confirmation.replaceChildren(panel(t("Review change","סקירת השינוי"),
        facts([[t("Operation","פעולה"),lifecycle[op]],[t("Scope","תחום"),scopeName(scope)],
          [t("Applies to","חל על"),scope==="global" ? t("All projects","כל הפרויקטים") : project],
          [t("Skill ID","מזהה מיומנות"),slug],[t("Version","גרסה"),version],
          [t("Definition digest","גיבוב ההגדרה"),state.digest]]),
        actions(control(t("Confirm change","אישור השינוי"),()=>change(op),"primary"),
          control(t("Cancel","ביטול"),()=>confirmation.replaceChildren()))));
    }
    if (admin) {
      controls.append(control(t("Draft next version","יצירת טיוטת גרסה"),()=>draft(state)),
        control(lifecycle.validate,()=>change("validate")));
      if (state.validated) controls.append(control(lifecycle.test,()=>change("test")));
      if (state.tested && !active) {
        const previouslyEnabled = history.filter(row=>row.ever_enabled).map(row=>row.version);
        const rollbackBase = active_version ?? Math.max(0,...previouslyEnabled);
        const op = previouslyEnabled.includes(version) && version < rollbackBase ? "rollback" : "enable";
        controls.append(control(lifecycle[op],()=>review(op),"primary"));
      }
      if (active) controls.append(control(lifecycle.disable,()=>review("disable"),"danger"));
    }
    const input = el("textarea",{dir:"ltr",required:true,rows:3,maxlength:8192});
    input.value = json(Object.fromEntries(Object.entries(definition.inputs).map(([key,spec])=>[
      key, spec.default ?? ({text:"",integer:0,boolean:false})[spec.type],
    ])));
    const execute = active ? el("form",{class:"form",onsubmit:run(async()=>{
      const value = await call(path+"/run","POST",{version,inputs:JSON.parse(input.value)});
      result.replaceChildren(panel(t("Execution receipt","אסמכתת ביצוע"),report(value)));
      if (admin) {
        receiptInput.value = value.receipt_id;
        receiptOptions((await call("/receipts?limit=20")).items);
      }
    })},field(t("Skill inputs (JSON)","קלט למיומנות (JSON)"),input),submit(t("Run skill","הרצת המיומנות"))) : null;
    details.replaceChildren(panel(titleFor(state),el("p",{dir:"auto"},definition.description),
      facts([[t("Scope","תחום"),scopeName(scope)],[t("Skill ID","מזהה מיומנות"),slug],
        [t("Active version","גרסה פעילה"),active_version],[t("Validated","ההגדרה נבדקה"),state.validated ? t("Yes","כן") : t("No","לא")],
        [t("Tests","בדיקות"),state.test_result ? t("Passed","עברו")+" "+state.test_result.passed+" · "+
          t("Failed","נכשלו")+" "+state.test_result.failed : t("Not run","טרם הורצו")],
        [t("Permissions","הרשאות"),state.capabilities.join(", ")]]),
      field(t("Inspect version","בדיקת גרסה"),selector),
      state.origin ? el("details",{},el("summary",{},t("Derived from execution","נגזר מהרצה")),report(state.origin)) : null,
      el("details",{},el("summary",{},t("Definition and tests","הגדרה ובדיקות")),report(definition),
        state.test_result ? report(state.test_result) : null),controls,confirmation,execute,result));
    details.querySelector("h2").tabIndex = -1;
  }
  const receiptInput = admin ? keyField() : null, derivedSlug = admin ? keyField() : null;
  const recentReceipt = admin ? el("select",{onchange:()=>{receiptInput.value=recentReceipt.value;}}) : null;
  function receiptOptions(items) {
    recentReceipt.replaceChildren(el("option",{value:""},t("Choose a receipt","בחירת אסמכתה")),
      items.map(row=>el("option",{value:row.receipt_id},row.slug," · ",versionTitle(row.version)," · ",row.created_at)));
    recentReceipt.value = receiptInput.value;
  }
  const parameterStep = el("input",{type:"number",min:1,max:6,value:1});
  const parameterName = el("input",{dir:"ltr",maxlength:32});
  const newTrigger = el("input",{dir:"auto",maxlength:160});
  const derive = admin ? el("details",{class:"panel"},el("summary",{},t("Create a draft from a receipt","יצירת טיוטה מאסמכתה")),
    el("form",{class:"form",onsubmit:run(async()=>{
      const row = await call("/derive","POST",{receipt_id:receiptInput.value.trim(),slug:derivedSlug.value.trim(),expected_generation:0,
        ...(parameterName.value.trim() ? {parameterize:{step:Number(parameterStep.value)-1,
          argument:parameterName.value.trim(),trigger:newTrigger.value.trim()}} : {})});
      matches.replaceChildren(); await refresh(); await inspect(row,row.version);
    })},field(t("Recent executions","הרצות אחרונות"),recentReceipt),field(t("Receipt ID","מזהה אסמכתה"),receiptInput),field(t("New skill ID","מזהה המיומנות החדשה"),derivedSlug),
    el("details",{},el("summary",{},t("Turn a constant into a required input","הפיכת ערך קבוע לקלט חובה")),
      field(t("Step number","מספר צעד"),parameterStep),field(t("Text argument","שם ארגומנט הטקסט"),parameterName),
      field(t("New trigger phrase","ביטוי הפעלה חדש"),newTrigger)),
    submit(t("Create derived draft","יצירת טיוטה נגזרת")))) : null;
  view.append(notice,body);
  body.append(el("div",{class:"schedule-dashboard skills-layout"},
    el("div",{class:"stack"},panel(t("Find an enabled skill","חיפוש מיומנות פעילה"),
        el("form",{class:"form",onsubmit:run(async()=>{
          const found = await call("/discover?q="+encodeURIComponent(query.value));
          matches.replaceChildren(links(found.items));
        })},field(t("Task or trigger","משימה או ביטוי הפעלה"),query),submit(t("Discover skills","חיפוש מיומנויות"))),matches),
      panel(t("Skill catalog","קטלוג מיומנויות"),
        actions(admin ? control(t("New skill","מיומנות חדשה"),()=>draft(null),"primary") : null,
          control(t("Refresh catalog","רענון הקטלוג"),refresh)),catalog,metadata),derive),
    el("div",{class:"stack skill-inspector"},editor,details)));
  run(refresh)();
  return () => page.abort();
}
