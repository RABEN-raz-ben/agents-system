import { loadDynamicEvaluation } from "./dynamic-evaluation.js";
import { api, t } from "./app.js";
import { actions, button, el, facts, field, panel } from "./dom.js";

const labels = {
  qualified_for_review:["Pending review","ממתין לבדיקה"], regressed:["Regression","נסיגה"],
  inconclusive:["Inconclusive","ללא הכרעה"], failed:["Failed","נכשל"], blocked:["Blocked","חסום"],
  interrupted:["Interrupted","נקטע"], running:["Running","בביצוע"], completed:["Completed","הושלם"],
  "model-policy-study":["Model policy study","ניסוי מדיניות מודל"], improvement:["Software improvement","שיפור תוכנה"],
  inventory_only:["Local inventory preflight","בדיקת זמינות מודל מקומי"], local_model:["Local model execution","הרצת מודל מקומי"],
  reviewed_recipe:["Reviewed software recipe","מתכון תוכנה שנבדק"], local_model_oci:["Local model and OCI sandbox","מודל מקומי וארגז חול OCI"],
  fixture:["Simulated fixture","סביבת בדיקה מדומה"], unavailable:["Runtime unavailable","סביבת ההרצה אינה זמינה"],
  unattributed:["Evidence source unrecorded","מקור הראיות לא תועד"],
  installed_loopback_model_unavailable:["Installed local model unavailable","המודל המקומי המותקן אינו זמין"],
  model_unavailable:["Model unavailable","המודל אינו זמין"], sandbox_unavailable:["Sandbox unavailable","ארגז החול אינו זמין"],
  workflow:["Workflow","תהליך עבודה"], routing:["Routing","ניתוב"], prompt:["Prompt","הנחיה"],
  observe:["Observe","תצפית"], reproduce:["Reproduce","שחזור"], hypothesis:["Hypothesis","השערה"],
  candidate:["Candidate","גרסה מועמדת"], evaluate:["Evaluate","הערכה"], compare:["Compare","השוואה"],
  report:["Report","דוח"], "request-review":["Request review","בקשת בדיקה"],
};
const label = code => labels[code] ? t(...labels[code]) : code;
const date = value => el("time",{datetime:value},new Intl.DateTimeFormat(document.documentElement.lang,
  {dateStyle:"medium",timeStyle:"short"}).format(new Date(value)));
const text = (en,he) => el("p",{class:"muted"},t(en,he));
const hash = value => el("bdi",{dir:"ltr",class:"code break"},value);
const idLine = (en,he,value) => el("p",{},t(en,he)," · ",hash(value));
const score = (v,total) => v + "/" + total;
const rejected = run => run.candidates.some(c=>c.verdict==="regressed" || c.verdict==="inconclusive");
const failure = run => ["failed","blocked","interrupted"].includes(run.verdict || run.status);
function metrics(candidate, legacy=false) {
  return facts([[legacy ? t("Baseline","גרסת בסיס") : t("Held-out baseline","גרסת בסיס במקרי הבוחן"),score(candidate.baseline,candidate.cohort)],
    [legacy ? t("Candidate","גרסה מועמדת") : t("Held-out candidate","גרסה מועמדת במקרי הבוחן"),score(candidate.candidate,candidate.cohort)],
    [legacy ? t("Regressions","נסיגות") : t("Regressions across all checks","נסיגות בכלל הבדיקות"),candidate.regressions]]);
}

export function laboratoryPage(view) {
  const life = new AbortController(), content = el("div",{class:"stack"}), status = el("p",{role:"status"});
  const refresh = button(t("Refresh experiments","רענון הניסויים"),load);
  const dynamic = el("div",{});
  view.append(actions(refresh),status,dynamic,content);
  function render(data) {
    if (!data.available) {
      content.replaceChildren(data.configured
        ? text("The lab has not exported a review snapshot yet.","המעבדה עדיין לא ייצאה תמונת מצב לבדיקה.")
        : text("A lab review export has not been configured.","טרם הוגדר ייצוא דוחות מהמעבדה."));
      return;
    }
    const {experiments,learnings,items} = data;
    const history = el("div",{class:"stack"}), pending = el("div",{class:"stack"}), learning = el("div",{class:"stack"});
    const filter = el("select",{onchange:drawHistory},[
      ["all",t("All experiments","כל הניסויים")],["failure",t("Failed, blocked or interrupted","נכשלו, נחסמו או נקטעו")],
      ["rejected",t("With rejected candidates","עם גרסאות מועמדות שנדחו")],
    ].map(([value,title])=>el("option",{value},title)));
    function inspect(id) {
      filter.value = "all"; drawHistory();
      const target = [...history.children].find(node=>node.dataset.experiment===id);
      if (target) { target.open = true; target.scrollIntoView({block:"nearest"}); target.querySelector("summary").focus(); }
    }
    function drawHistory() {
      const shown = experiments.filter(run => filter.value==="all" || (filter.value==="failure" ? failure(run) : rejected(run)));
      history.replaceChildren(...shown.map(run=>el("details",{class:"note","data-experiment":run.experiment},
        el("summary",{},label(run.verdict || run.status)," · ",date(run.created_at)),idLine("Experiment ID","מזהה הניסוי",run.experiment),
        facts([[t("Run state","מצב הרצה"),label(run.status)],[t("Completed stages","שלבים שהושלמו"),
          run.stages.map(label).join(" · ") || "—"]]),
        run.candidates.map(candidate=>el("section",{class:"note"},el("h4",{},label(candidate.kind)," · ",label(candidate.verdict)),
          metrics(candidate),idLine("Candidate SHA-256","גיבוב המועמד SHA-256",candidate.id))))));
      if (!shown.length) history.append(text("No matching experiments.","לא נמצאו ניסויים תואמים."));
    }
    for (const run of experiments.filter(r=>r.status==="completed" && r.verdict==="qualified_for_review")) {
      for (const candidate of run.candidates.filter(c=>c.verdict==="qualified_for_review")) {
        pending.append(el("article",{class:"note"},el("h3",{},label(candidate.kind)),idLine("Candidate SHA-256","גיבוב המועמד SHA-256",candidate.id),
          metrics(candidate),button(t("Inspect experiment","בדיקת הניסוי"),()=>inspect(run.experiment))));
      }
    }
    if (!pending.hasChildNodes()) pending.append(text("No general experiment candidates awaiting review.","אין מועמדים מניסויים כלליים הממתינים לבדיקה."));
    for (const record of learnings) {
      learning.append(el("article",{class:"note"},el("strong",{},label(record.verdict))," · ",date(record.recorded_at),
        facts([[t("Qualified candidates","גרסאות שעברו הערכה"),record.qualified],[t("Rejected candidates","גרסאות שנדחו"),record.rejected],
          [t("Reproduced failures","כשלים ששוחזרו"),record.reproduced]]),
        button(t("Inspect experiment","בדיקת הניסוי"),()=>inspect(record.experiment))));
    }
    if (!learnings.length) learning.append(text("No learning records in this snapshot.","אין רשומות למידה בתמונת מצב זו."));
    const older = items.length ? panel(t("Retrieval experiments","ניסויי אחזור"),items.map(item=>
      el("details",{class:"note"},el("summary",{},item.recipe," · ",item.state==="review" ? label("qualified_for_review") : t("Rejected","נדחה")),
        metrics(item,true),idLine("Experiment ID","מזהה הניסוי",item.experiment)))) : null;
    drawHistory();
    content.replaceChildren(text(
      "General experiments measure Relay’s local planning and routing on synthetic tasks. Review and staging take place in the lab.",
      "הניסויים הכלליים מודדים תכנון וניתוב מקומיים של Relay במשימות מלאכותיות. בדיקת המועמדים והכנת גרסאות מתבצעות במעבדה."),
      panel(t("Pending proposals","הצעות הממתינות לבדיקה"),pending),
      el("div",{class:"schedule-dashboard"},panel(t("Experiment history","היסטוריית ניסויים"),
        field(t("Filter experiments","סינון ניסויים"),filter),history),
        panel(t("Learning records","רשומות למידה"),learning)));
    if (data.studies?.length) {
      content.append(panel(t("Model and software studies","ניסויי מודלים ותוכנה"),data.studies.map(row=>
        el("details",{class:"note","data-study":row.experiment},
          el("summary",{},label(row.kind)," · ",label(row.verdict || row.status)," · ",date(row.created_at)),
          idLine("Experiment ID","מזהה הניסוי",row.experiment),
          facts([[t("Evidence source","מקור הראיות"),label(row.evidence)],
            [t("Run state","מצב הרצה"),label(row.status)],
            ...(row.reason ? [[t("Blocker","חסם"),label(row.reason)]] : []),
            ...(row.calls != null ? [[t("Recorded model calls","קריאות מודל שתועדו"),row.calls]] : []),
            ...(row.candidates != null ? [[t("Candidate count","מספר מועמדים"),row.candidates]] : [])])))));
    }
    if (older) content.append(older);
  }
  async function load() {
    if (refresh.disabled) return;
    refresh.disabled=true; status.textContent=t("Loading…","בטעינה…");
    const evaluation = loadDynamicEvaluation(dynamic,life.signal);
    try { const data=await api("lab/dashboard","GET",undefined,life.signal); if (!life.signal.aborted) {render(data);status.textContent="";} }
    catch { if(!life.signal.aborted){content.replaceChildren();status.textContent=t("Lab review snapshot unavailable.","תמונת המצב של המעבדה אינה זמינה.");} }
    finally {await evaluation;refresh.disabled=false;}
  }
  load();
  return ()=>life.abort();
}
