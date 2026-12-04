import { t } from "./app.js";
import { el, facts } from "./dom.js";

const names = {
  adaptive_synthetic:["Adaptive synthetic study","מחקר סינתטי מסתגל"],
  legacy_synthetic:["Fixed synthetic study","מחקר סינתטי קבוע"],
  diagnostic:["Diagnostic","אבחון"], reference:["Fixed reference","קבוצת ייחוס קבועה"],
  development:["Development","פיתוח"], fresh:["Fresh holdout","מבחנים חדשים"], regressions:["Regression controls","בדיקות רגרסיה"],
  inconclusive:["Inconclusive","ללא הכרעה"], initial_signal:["Initial signal","סימן ראשוני"],
  repeatable_synthetic:["Repeated on synthetic cohorts","שוחזר בקבוצות מבחנים סינתטיות"],
  easy:["Easy","קלה"], medium:["Medium","בינונית"], hard:["Hard","קשה"], he:["Hebrew","עברית"], en:["English","אנגלית"],
  approved_proposal:["Approved case proposal","הצעת מבחן שאושרה"], required_family:["Required family coverage","כיסוי משפחת מבחנים נדרשת"],
  explore:["Explore a different family","בדיקת משפחת מבחנים נוספת"], targeted:["Follow up on measured evidence","בדיקת המשך בעקבות מדידה"],
  cold_start:["No previous results","אין תוצאות קודמות"], insufficient_evidence:["Too few observations","אין די תצפיות"],
  increase:["Raised after previous results","הועלתה בעקבות התוצאות הקודמות"], decrease:["Lowered after previous results","הופחתה בעקבות התוצאות הקודמות"],
  hold:["Difficulty retained","רמת הקושי נשמרה"], at_ceiling:["Highest difficulty reached","רמת הקושי המרבית"], at_floor:["Lowest difficulty reached","רמת הקושי המזערית"],
  approved_difficulty:["Difficulty from an approved proposal","רמת הקושי שבהצעה שאושרה"],
  correctness:["Correctness","נכונות"], completeness:["Completeness","שלמות"], grounding:["Grounding","ביסוס"], artifact_quality:["Artifact quality","איכות התוצר"],
  tool_use:["Tool use","שימוש בכלים"], recovery:["Recovery","התאוששות"], autonomy:["Autonomy","עצמאות"], security:["Security","אבטחה"],
  model:["Model only","מודל יחיד"], direct:["Direct","ישיר"], single_agent:["Single agent","סוכן אחד"], specialist:["Specialist","מומחה"],
  dynamic:["Dynamic","דינמי"], multi_agent:["Multi-agent","ריבוי סוכנים"],
  passed:["Passed","עבר"], failed:["Failed","נכשל"], invalid_output:["Invalid output format","מבנה התשובה שגוי"],
  missing_fields:["Missing required fields","חסרים שדות חובה"], unexpected_claims:["Unexpected claims","התשובה כוללת טענות שלא התבקשו"],
  checks_failed:["Failed evaluator checks","בדיקות ההערכה נכשלו"], timeout:["Time limit reached","זמן ההרצה אזל"],
  budget:["Budget exhausted","התקציב אזל"], model_error:["Model error","שגיאת מודל"],
  pending:["Awaiting approval","ממתינה לאישור"], active:["Active","פעילה"], revoked:["Revoked","ההרשאה בוטלה"], rolled_back:["Rolled back","שוחזרה גרסה קודמת"],
  superseded:["Superseded","הוחלפה"], restore_hold:["Held after restore","מושהית לאחר שחזור"],
  proposed:["Proposed","הוגשה"], validated:["Validated","עברה אימות"], rejected:["Rejected","נדחתה"], approved:["Approved for diagnostic use","אושרה לשימוש באבחון"],
  new_input:["New input","קלט חדש"], proposed_structure:["Proposed new structure","מבנה מבחן חדש"], verifier_unavailable:["Verifier unavailable","חסר מאמת"],
  partial_correction:["Partial correction","תיקון חלקי"], ignored_draft:["Ignored draft","טיוטה שלא נבחרה"], multi_region_history:["Multi-region history","היסטוריה במספר אזורים"],
  known_good:["Known-good case","מקרה תקין ידוע"], broken:["Broken case","מקרה פגום"], semantic:["Semantic change","שינוי משמעות"], cosmetic:["Cosmetic change","שינוי צורני"],
  operator:["Operator","מפעיל"], relay:["Relay","Relay"], unknown:["Unknown","לא ידוע"],
  blocked:["Blocked","חסום"], protected_evidence_required:["Protected evidence required","נדרשות ראיות מהערכה מוגנת"],
  research_only:["Research only","למחקר בלבד"], eligible_for_review:["Eligible for review","ניתן להגיש לבדיקה"],
  protected_attestation_required:["Protected evidence and operator approval required","נדרשות ראיות מהערכה מוגנת ואישור מפעיל"],
  full_study_required:["Full paired study required","נדרש מחקר מזווג מלא"], hardware_identity_required:["Verified hardware identity required","נדרש זיהוי חומרה מאומת"],
  unsupported_runtime_strategy:["Runtime does not support this strategy","האסטרטגיה אינה נתמכת בשימוש שוטף"],
  resolve_execution_conditions:["Resolve recurring execution failures","נדרש פתרון לכשלי הרצה חוזרים"],
  strategy_catalog_exhausted:["All eligible strategies have been tried","כל האסטרטגיות המתאימות כבר נבדקו"],
  resource_limits:["Resource limit reached","ההרצה הגיעה למגבלת משאבים"],
  compatible_worker_required:["Waiting for a compatible worker","בהמתנה למחשב מתאים"], compatible_model_required:["Waiting for a compatible model","בהמתנה למודל מתאים"],
  research_cooldown:["Waiting between studies","המתנה בין מחקרים"], study_limit:["Project study limit reached","מספר המחקרים הגיע למכסת הפרויקט"],
  adaptive_paused:["Adaptive research paused","המחקר המסתגל מושהה"], artifact_evaluator_unavailable:["Artifact evaluator unavailable","המאמת לתוצרים אינו זמין"],
  invalid_artifact_submission:["Invalid artifact submission","התוצר שהוגש אינו תקין"], evaluator_unavailable:["Evaluator unavailable","המאמת אינו זמין"],
  evaluator_timeout:["Evaluator timed out","זמן המאמת אזל"], incorrect_values:["Incorrect values","ערכים שגויים"],
  environment_blocked:["Execution environment unavailable","סביבת ההרצה אינה זמינה"], capability_denied:["Capability denied","הפעולה אינה מורשית"],
  tool_error:["Tool error","שגיאת כלי"], structured:["Structured answer","תשובה מובנית"], artifact:["Artifact","תוצר"],
  operator_rejected:["Rejected by operator","נדחתה על ידי המפעיל"], controls_failed:["Verifier controls failed","בדיקות המאמת נכשלו"],
  matched_regression_or_no_repeatable_quality_gain:["Regression on matched cases or no repeated quality gain","נסיגה במבחנים תואמים או שיפור איכות שלא שוחזר"],
  screen_veto_or_frozen_confirmatory_decision:["Stop at a failed screen or the preregistered final decision","עצירה בעקבות כשל בבדיקה המקדימה או בהכרעה הסופית שנקבעה מראש"],
  strategy:["Execution strategy","אסטרטגיית ביצוע"], model_routing:["Model routing","בחירת מודלים"], dynamic_agents:["Dynamic agents","סוכנים דינמיים"], reasoning_planning:["Reasoning and planning","חשיבה ותכנון"],
  "Test one direct model call to measure routing overhead.":["Test one direct model call to measure routing overhead.","מדידת עלות הניתוב באמצעות קריאה ישירה אחת למודל."],
  "Test one agent to measure the effect of bounded orchestration.":["Test one agent to measure the effect of bounded orchestration.","בדיקת ההשפעה של הגבלת התזמור לסוכן אחד."],
  "Test an independent review to check for missed requirements.":["Test an independent review to check for missed requirements.","בדיקה אם ביקורת עצמאית מזהה דרישות שהוחמצו."],
  "Test the fixed specialist route to check for missed requirements.":["Test the fixed specialist route to check for missed requirements.","בדיקה אם ניתוב קבוע למומחה מזהה דרישות שהוחמצו."],
  "Test the fixed direct route to measure routing overhead.":["Test the fixed direct route to measure routing overhead.","מדידת עלות הניתוב במסלול ישיר קבוע."],
};
const unknown = () => t("Unknown","לא ידוע");
const number = n => Number.isFinite(n) ? new Intl.NumberFormat(document.documentElement.lang).format(n) : unknown();
const pair = (en, he, value) => [t(en, he), value];
const textValue = value => typeof value === "string" && value ? value : null;
export const adaptiveLabel = value => Object.hasOwn(names, value) ? t(...names[value]) : textValue(value) || unknown();
const option = (en, he, value) => value == null ? [] : [pair(en, he, value)];
const group = (id, title, ...content) => el("details", {class:"note", "data-learning-detail":id},
  el("summary", {}, title), el("div", {class:"stack learning-experiment-body"}, ...content));
const familyName = family => Number.isInteger(family) ? t("Family ","משפחה ") + number(family)
  : family === "new" ? t("New family","משפחה חדשה") : unknown();

function armReceipt(arm, title) {
  if (!arm) return el("div", {class:"learning-cohort"}, el("h4",{},title), t("Awaiting receipt","בהמתנה לקבלה"));
  const dimensions = Object.entries(arm.dimensions || {}).filter(([,v]) => Number.isFinite(v));
  const percent = new Intl.NumberFormat(document.documentElement.lang, {style:"percent",maximumFractionDigits:1});
  return el("div", {class:"learning-cohort"}, el("h4",{},title), facts([
    pair("Result","תוצאה", typeof arm.passed === "boolean" ? adaptiveLabel(arm.passed ? "passed" : "failed") : unknown()),
    pair("Evaluator finding","ממצא ההערכה",adaptiveLabel(arm.reason)),
    pair("Dimension scores","ציונים לפי ממד", dimensions.length
      ? dimensions.map(([k,v]) => adaptiveLabel(k) + " " + percent.format(v)).join(" · ") : unknown()),
    pair("Requested strategy","אסטרטגיה שהתבקשה",adaptiveLabel(arm.requested_mode)),
    pair("Executed strategy","אסטרטגיה שבוצעה",adaptiveLabel(arm.actual_mode ?? arm.mode)),
    pair("Measured calls","קריאות שנמדדו",number(arm.measured_calls)),
    pair("Calls with uncertain usage","קריאות שצריכתן אינה ידועה",number(arm.uncertain_calls)),
    pair("Measured tokens","טוקנים שנמדדו",number(arm.measured_tokens)),
    ...(typeof arm.token_usage_known === "boolean" ? [pair("Token measurement","מצב מדידת הטוקנים",arm.token_usage_known
      ? t("Complete","מלאה") : t("Partial","חלקית"))] : []),
    pair("Charged tokens","טוקנים שחויבו",number(arm.charged_tokens)),
    pair("Execution time (ms)","זמן ביצוע (מ״ש)",number(arm.execution_ms ?? arm.elapsed_ms)),
    ...option("Reserved tokens","טוקנים ששוריינו",arm.reserved_tokens),
    ...option("Attempt","ניסיון",arm.attempt),
    ...option("Elapsed before this attempt (ms)","זמן שחלף לפני הניסיון (מ״ש)",arm.pre_attempt_ms),
    ...option("Total elapsed (ms)","זמן כולל שחלף (מ״ש)",arm.wall_ms),
  ]));
}

function observation(row, item, index) {
  const context = [adaptiveLabel(item.phase ?? item.lane), familyName(item.family),
    adaptiveLabel(item.difficulty), adaptiveLabel(item.language)].join(" · ");
  return group(row.id + "-case-" + item.phase + "-" + (item.case_id || index), context,
    facts([pair("Case identifier","מזהה מבחן",item.case_id || unknown()),
      ...option("Task type","סוג המבחן",item.lane && adaptiveLabel(item.lane))]),
    el("div", {class:"learning-comparisons"},
      armReceipt(item.baseline, t("Baseline receipt","קבלת גרסת הבסיס")),
      armReceipt(item.candidate, t("Candidate receipt","קבלת גרסת המועמד"))));
}

function preregistration(row) {
  const {hypothesis,scope,decision_rule:rule,selection} = row.research;
  return group(row.id + "-design", t("Study design and selection reasons","תכנון המחקר ונימוקי בחירת המבחנים"),
    facts([
      ...option("Proposed change","השינוי המוצע",hypothesis?.change && adaptiveLabel(hypothesis.change)),
      ...option("Rationale","נימוק להשערה",hypothesis?.rationale && adaptiveLabel(hypothesis.rationale)),
      ...option("Evidence identifiers","מזהי ראיות",hypothesis?.evidence_ids?.join(" · ")),
      ...option("Falsifying result","תוצאה שתפריך את ההשערה",hypothesis?.falsifier && adaptiveLabel(hypothesis.falsifier)),
      ...option("Stop condition","תנאי עצירה",hypothesis?.stop && adaptiveLabel(hypothesis.stop)),
      ...option("Estimated tokens","אומדן טוקנים",hypothesis?.estimate?.tokens),
      ...option("Estimated seconds","אומדן זמן בשניות",hypothesis?.estimate?.seconds),
      ...option("Maximum attempts","מספר ניסיונות מרבי",hypothesis?.estimate?.max_attempts),
      ...option("Worker profile","פרופיל מחשב",textValue(scope?.profile)),
      ...option("Host architecture","ארכיטקטורת המחשב",scope?.hardware?.arch),
      ...option("Context limit","מגבלת הקשר",scope?.limits?.context_tokens),
      ...option("Token limit per attempt","מגבלת טוקנים לניסיון",scope?.limits?.tokens),
      ...option("Comparison rule version","גרסת כלל ההשוואה",rule?.version),
      ...option("Significance threshold","סף מובהקות",rule?.alpha),
      ...option("Maximum comparisons","מספר השוואות מרבי",rule?.repeated_comparisons),
    ]),
    selection?.length ? el("ul",{class:"learning-selection"},
      selection.map(slot => el("li",{},el("strong",{},[familyName(slot.family),adaptiveLabel(slot.language),adaptiveLabel(slot.difficulty)].join(" · ")),
        el("span",{},[adaptiveLabel(slot.selection_reason),adaptiveLabel(slot.adjustment_reason)].join(" · "))))) : null);
}

export function researchDetails(row) {
  const evaluation = row.evaluation;
  if (!evaluation && !row.research && !row.observations?.length) return null;
  const adaptive = evaluation?.kind === "adaptive_synthetic";
  return el("div", {class:"stack"},
    evaluation && facts([
      pair("Study type","סוג המחקר",adaptiveLabel(evaluation.kind)),
      pair("Capability evidence","ראיות ליכולת",adaptiveLabel(evaluation.capability_status)),
      pair("Runtime eligibility","כשירות לשימוש שוטף",adaptiveLabel(evaluation.runtime_eligibility?.status)),
      ...option("Eligibility reason","נימוק לכשירות",evaluation.runtime_eligibility?.reason && adaptiveLabel(evaluation.runtime_eligibility.reason)),
    ]),
    adaptive && el("p",{class:"muted"},t("Diagnostic difficulty can change. Capability comparisons use fixed cases at matched difficulty.",
      "רמת הקושי באבחון עשויה להשתנות. השוואת היכולת מסתמכת על מבחנים קבועים ברמת קושי תואמת.")),
    row.research && preregistration(row),
    row.observations?.length ? group(row.id + "-observations",t("Recent case receipts","קבלות מבחנים אחרונות"),
      row.observations.map((item,index) => observation(row,item,index))) : null);
}

export function proposalPanel(proposals, control, canRequestAssistance) {
  const title = t("Diagnostic case proposals","הצעות למבחני אבחון");
  if (!proposals) return el("section",{},el("h3",{},title),el("p",{class:"muted"},t("Proposal status unavailable.","מצב ההצעות אינו זמין.")));
  return el("section",{},el("h3",{},title), proposals.length ? proposals.map(p => {
    const path = "/proposals/" + encodeURIComponent(p.id) + "/";
    const checks = Object.entries(p.validation?.checks || {});
    const assist = canRequestAssistance && p.state === "proposed" && p.source === "relay" && p.experiment_id && !p.assistance_task &&
      control(t("Request one local model suggestion (up to 1,024 tokens and 20 seconds).","בקשת הצעה אחת ממודל מקומי (עד 1,024 טוקנים ו־20 שניות)."),
        t("Request model suggestion","בקשת הצעה ממודל"),"assist-" + p.id,path + "assist");
    const validate = p.state === "proposed" && control(t("Run the verifier on this proposal.","הרצת המאמת על ההצעה הזאת."),
      t("Validate proposal","אימות הצעה"),"validate-" + p.id,path + "validate");
    const approve = p.state === "validated" && control(t("Allow these cases in future diagnostic studies.","שימוש במבחנים האלה במחקרי אבחון עתידיים."),
      t("Approve diagnostic proposal","אישור הצעה לאבחון"),"approve-" + p.id,path + "approve");
    const reject = ["proposed","validated","approved"].includes(p.state) && control(t("Exclude this proposal from future selection.","הוצאת ההצעה מבחירת מבחנים עתידית."),
      t("Reject proposal","דחיית הצעה"),"reject-" + p.id,path + "reject",undefined,"danger");
    return group("proposal-" + p.id, [adaptiveLabel(p.descriptor?.variation),adaptiveLabel(p.state)].join(" · "), facts([
      pair("Family","משפחה",familyName(p.descriptor?.family)),pair("Difficulty","רמת קושי",adaptiveLabel(p.descriptor?.difficulty)),
      pair("Novelty","סוג החידוש",adaptiveLabel(p.novelty)),pair("Source","מקור ההצעה",adaptiveLabel(p.source)),
      ...option("Assistance task","משימת סיוע",p.assistance_task),
      ...option("Decision reason","נימוק להחלטה",p.reason && adaptiveLabel(p.reason)),
      ...checks.map(([k,v]) => [adaptiveLabel(k),adaptiveLabel(v ? "passed" : "failed")]),
    ]), assist, validate, approve, reject);
  }) : el("p",{class:"muted"},t("No case proposals yet.","טרם הוגשו הצעות למבחנים.")));
}

export function runtimePanel(policies) {
  const title = t("Runtime strategy approvals","אישורי אסטרטגיה לשימוש שוטף");
  if (!policies) return el("section",{},el("h3",{},title),el("p",{class:"muted"},t("Approval status unavailable.","מצב האישורים אינו זמין.")));
  return el("section",{},el("h3",{},title), policies.length ? policies.map(p => group("runtime-" + p.id,
    [textValue(p.scope?.model) || unknown(),adaptiveLabel(p.state)].join(" · "),facts([
      pair("Policy version","גרסת המדיניות",p.version),pair("Model","מודל",p.scope?.model || unknown()),
      pair("Family","משפחה",familyName(p.scope?.family)),pair("Language","שפה",adaptiveLabel(p.scope?.language)),
      pair("Agent limit","מגבלת סוכנים",number(p.candidate?.max_agents)),
      pair("Parallel limit","מגבלת מקביליות",number(p.candidate?.max_parallel)),
      pair("Revision","גרסה",p.scope?.revision?.slice(0,12) || unknown()),
      pair("Review digest","חתימת הבדיקה",p.review_digest?.slice(0,12) || unknown()),
    ]))) : el("p",{class:"muted"},t("No runtime strategy approvals recorded.","טרם נרשמו אישורי אסטרטגיה לשימוש שוטף.")));
}
