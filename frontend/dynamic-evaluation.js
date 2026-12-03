import { api, t } from "./app.js";
import { button, el, facts, field, panel } from "./dom.js";

const score = metric => metric.scored ? metric.passed + "/" + metric.scored : "—";
const timestamp = value => new Date(value).toLocaleString(document.documentElement.lang);
const profiles = {
  quick:["Quick","מהירה"], standard:["Standard","רגילה"], deep:["Deep","מעמיקה"], release:["Release","גרסת שחרור"], pr:["Pull request","בקשת מיזוג"],
};
const outcomes = {
  finished:["Finished","הסתיימה"], paused:["Paused","מושהית"], interrupted:["Interrupted","נקטעה"], running:["Running","בביצוע"],
  identity_changed:["Model identity changed","זהות המודל השתנתה"], fail:["Failed","נכשלה"], blocked:["Blocked","חסומה"],
  error:["Error","שגיאה"], budget:["Budget exhausted","התקציב אזל"], timeout:["Timed out","הזמן אזל"], undecidable:["Undecidable","ללא הכרעה"],
};
const metrics = {
  reasoning:["Reasoning","חשיבה"], research:["Research","מחקר"], software:["Software","תוכנה"],
  tools:["Tools and automation","כלים ואוטומציה"], memory_agents:["Memory and agents","זיכרון וסוכנים"],
  safety_recovery_improvement:["Safety and recovery","בטיחות והתאוששות"],
  easy:["Easy","קל"], medium:["Medium","בינוני"], hard:["Hard","קשה"],
  artifact:["Executable artifacts","תוצרים להפעלה"], structured:["Structured answers","תשובות מובנות"],
};
const blockers = {
  artifact_sandbox_required:["OCI sandbox required","נדרשת סביבת OCI"], artifact_sandbox_unavailable:["OCI sandbox unavailable","סביבת OCI אינה זמינה"],
  endpoint_unavailable:["Model endpoint unavailable","חיבור למודל אינו זמין"], model_missing:["Model missing","המודל אינו מותקן"],
  identity_unverified:["Model identity unavailable","לא ניתן לאמת את זהות המודל"], deadline:["Deadline exceeded","חריגה ממגבלת הזמן"],
  budget_exhausted:["Budget exhausted","חריגה מהתקציב"], checks_failed:["Criteria failed","קריטריונים נכשלו"],
  invalid_output:["Invalid response format","פורמט תשובה שגוי"], invalid_artifact_submission:["Invalid file submission","הגשת קבצים לא תקינה"],
};
const title = (catalog, key) => catalog[key] ? t(...catalog[key]) : key;
const code = value => el("bdi",{dir:"ltr",class:"code break"},value);


const trialStates = {
  ...outcomes,
  rejected:["Rejected","נדחה"], inconclusive:["Inconclusive","הראיות אינן מספיקות"],
  reviewable:["Ready for operator review","מוכן לביקורת מפעיל"],
};
const trialReasons = {
  ...blockers,
  model_identity_changed:["Model identity changed","זהות המודל השתנתה"],
  incomplete_or_unconfirmed_evidence:["Incomplete or unconfirmed evidence","ראיות חסרות או לא מאומתות"],
  regression:["Regression observed","זוהתה נסיגה"],
  required_controls_failed:["Required checks failed","בדיקות חובה נכשלו"],
  sample_too_small:["Sample too small","המדגם קטן מדי"],
  repeatable_quality_gain:["Repeated quality gain","שיפור איכות חוזר"],
  repeatable_token_savings:["Repeated token savings","חיסכון חוזר בטוקנים"],
  benefit_not_established:["Benefit unproven","לא הוכח יתרון"],
  revision_changed:["Git revision changed","גרסת Git השתנתה"],
  dynamic_execution_not_observed:["No dynamic execution observed","לא נצפה ביצוע דינמי"],
};
const trialStages = {
  development:["Development","פיתוח"], fresh:["Fresh cases","מקרים חדשים"], regressions:["Regression controls","בדיקות רגרסיה"],
};
const strategySources = {
  local_adviser:["Local model","מודל מקומי"], graded_signals:["Graded runs","הרצות שנבדקו"], operator:["Operator","מפעיל"],
};

function strategyView(candidates) {
  if (!candidates.length) return null;
  return el("section",{},el("h4",{},t("Experimental strategies","אסטרטגיות ניסיוניות")),
    candidates.map(candidate=>el("details",{class:"note","data-strategy-proposal":candidate.id},
      el("summary",{},code(candidate.digest.slice(0,12))," · ",title(strategySources,candidate.source)),
      facts([
        [t("Worker cap","מגבלת סוכנים"),candidate.settings.max_agents],
        [t("Parallel cap","מגבלת מקביליות"),candidate.settings.max_parallel],
        [t("Replan cap","מגבלת שינויי תוכנית"),candidate.settings.max_replans],
        [t("Independent review available","ביקורת עצמאית זמינה"),candidate.settings.independent_review ? t("Yes","כן") : t("No","לא")],
      ]),
      candidate.trials.length ? candidate.trials.map(trial=>el("details",{class:"note"},
        el("summary",{},title(trialStates,trial.state)," · ",code(trial.baseline)," · ",code(trial.model)),
        facts([
          ...(trial.reason ? [[t("Finding","ממצא"),title(trialReasons,trial.reason)]] : []),
          [t("Git revision","גרסת Git"),trial.revision],
          ...Object.entries(trial.comparisons).map(([stage,result])=>[
            title(trialStages,stage),
            t("Baseline ","בסיס ")+score(result.baseline)+t(", candidate ",", מועמד ")+score(result.candidate)
              +t(", paired ",", זוגות ")+result.paired+t(", losses ",", נסיגות ")+result.regressions,
          ]),
        ]))) : el("p",{class:"muted"},t("Awaiting an experiment.","ממתינה לניסוי.")))));
}

export async function loadDynamicEvaluation(target, signal) {
  try {
    const data = await api("lab/dynamic","GET",undefined,signal);
    if (signal.aborted) return;
    const select = el("select",{"aria-label":t("Profile","פרופיל")},Object.entries(profiles).filter(([key])=>key!=="pr").map(([key,names])=>el("option",{value:key},t(...names))));
    const command = el("code",{class:"break",dir:"ltr"});
    const showCommand = () => { command.textContent = "python -m lab --home /path/to/private-lab dynamic --profile " + select.value; };
    select.addEventListener("change",showCommand);showCommand();
    const control = el("details",{class:"note"},el("summary",{},t("Operator run command","פקודת הפעלה למפעיל")),
      field(t("Profile","פרופיל"),select),command);
    const schedules = data.schedules.length ? data.schedules.map(row=>{
      const status = el("span",{role:"status"});
      let requestId;
      const run = button(t("Run now","הרצה עכשיו"),async()=>{
        run.disabled=true;
        requestId ??= crypto.randomUUID?.() ?? Date.now()+"-"+Math.random().toString(16).slice(2);
        try {
          await api("projects/"+encodeURIComponent(row.project)+"/automations/"+encodeURIComponent(row.id)+"/run",
            "POST",{idempotency_key:requestId},signal);
          requestId=undefined;
          if (!signal.aborted) status.textContent=t("Queued for the lab worker.","נשלח לתור המעבדה.");
        } catch {
          if (!signal.aborted) status.textContent=t("Could not queue this evaluation.","לא ניתן לשלוח את ההערכה לתור.");
        } finally { if (!signal.aborted) run.disabled=false; }
      });
      return el("div",{class:"actions"},title(profiles,row.profile.replace("dynamic-",""))," · ",
        row.status==="enabled" && row.next_due && data.automation_enabled ? timestamp(row.next_due) : t("Paused","מושהה"),
        row.status==="enabled" && data.automation_enabled ? run : null,status);
    }) : [el("p",{class:"muted"},t("No active evaluation schedule.","אין תזמון הערכה פעיל."))];
    const runs = data.runs.map(row=>el("details",{class:"note","data-dynamic-run":row.id},
      el("summary",{},title(profiles,row.profile)," · ",title(outcomes,row.state)," · ",score(row.overall)," · ",timestamp(row.timestamp)),
      facts([
        [t("Evidence","ראיות"),row.evidence==="local_model" ? t("Local model lane","מסלול מודל מקומי") : t("Evaluator controls","בקרות הבודק")],
        [t("Model and mode","מודל ואופן ביצוע"),[row.model,row.mode==="controls" ? t("Controls","בקרות") : row.mode].filter(Boolean).join(" · ")],
        [t("Passed / scored","עברו / נבדקו"),score(row.overall)],
        [t("Outside scored denominator","מחוץ למכנה הבדיקה"),row.overall.sample-row.overall.scored],
        [t("Seconds / calls / tokens","שניות / קריאות / טוקנים"),[row.seconds,row.calls,row.tokens].join(" / ")],
        [t("Cost (USD)","עלות בדולרים"),row.cost_usd],
        [t("Seed","זרע שחזור"),row.seed],
        [t("Git revision","גרסת Git"),row.revision],
        ...(row.paired ? [[t("Paired / regressions / gains","זוגות / נסיגות / שיפורים"),
          [row.paired.count,row.paired.regressions,row.paired.gains].join(" / ")]] : []),
      ]),
      Object.entries(row.groups).map(([group,values])=>el("section",{},
        el("h4",{},title({category:["Capability","יכולת"],difficulty:["Difficulty","קושי"],lane:["Lane","מסלול"]},group)),
        facts(Object.entries(values).map(([name,metric])=>[title(metrics,name),score(metric)])))),
      row.issues.length ? el("details",{class:"note"},
        el("summary",{},t("Failures and blockers","כשלים וחסמים")," · ",row.issues.length),
        el("ul",{},row.issues.map(issue=>el("li",{},code(issue.id)," · ",code(issue.slug)," · ",
          title(outcomes,issue.outcome)," · ",title(blockers,issue.reason))))) : null,
      el("details",{class:"note"},el("summary",{},t("Replay this case queue","שחזור רשימת המשימות")),
        el("code",{class:"break",dir:"ltr"},"python -m lab --home /path/to/private-lab dynamic --replay "+row.id
          +(row.model ? " --model "+row.model+" --mode "+row.mode : "")
+(row.proposal ? " --strategy "+row.proposal : "")))));
    target.replaceChildren(panel(t("Dynamic evaluation","הערכה דינמית"),control,...schedules,strategyView(data.strategies || []),
      ...(runs.length ? runs : [el("p",{class:"muted"},data.configured ? t("No exported runs yet.","טרם יוצאו הרצות.") :
        t("The operator has not configured the evaluation export.","המפעיל עדיין לא הגדיר ייצוא הערכות."))])));
  } catch {
    if (!signal.aborted) target.replaceChildren(panel(t("Dynamic evaluation","הערכה דינמית"),
      el("p",{role:"status"},t("Evaluation summary unavailable.","סיכום ההערכה אינו זמין."))));
  }
}
