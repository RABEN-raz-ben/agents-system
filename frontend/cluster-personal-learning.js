import { t } from "./app.js";
import { button, el, facts } from "./dom.js";

const states = {
  off: ["Off", "כבויה"],
  stopping: ["Finishing the current task", "מסיימת את המשימה הנוכחית"],
  starting: ["Starting", "מתחילה"],
  offline: ["Waiting for the Mac", "ממתינה למק"],
  waiting_quota: ["Waiting for quota", "ממתינה למכסה"],
  blocked: ["Waiting for the Mac to be ready", "ממתינה שהמק יהיה מוכן"],
  running: ["Running a check", "מריצה בדיקה"],
  idle: ["Ready for the next check", "מוכנה לבדיקה הבאה"],
};
const stages = {
  diagnostic: ["Diagnostic", "אבחון"],
  reference: ["Reference", "ייחוס"],
  development: ["Development", "פיתוח"],
  fresh: ["Fresh evaluation", "הערכה חדשה"],
  regressions: ["Regression checks", "בדיקות רגרסיה"],
};
const format = n => new Intl.NumberFormat(document.documentElement.lang).format(n);
const ratio = (number, total) => el("bdi", {dir:"ltr"}, `${format(number)} / ${format(total)}`);
const remaining = scope => Math.max(0, scope.limit - scope.reserved);

function meter(title, value, max) {
  return el("progress", {"aria-label":title, value:Math.min(value, max), max:Math.max(max, 1)});
}

function quotaCard(budget, control, confirmAction, open) {
  const {project, cluster, reset_at: resetAt} = budget;
  const title = t("Daily learning quota", "מכסת למידה יומית");
  const sharedAvailable = remaining(cluster);
  const available = control.available_after_reset ?? Math.min(project.limit, sharedAvailable);
  const availableNow = control.available ?? Math.min(remaining(project), available);
  const resetGain = available - availableNow;
  const minimum = control.batch_tokens ?? 12_000;
  const reset = control.can_reset && resetGain > 0;
  const resetDescription = t(
    `Restore ${format(resetGain)} available reserved tokens for this project. Today's totals and results are kept.`,
    `האיפוס יחזיר ${format(resetGain)} טוקנים זמינים לשריון בפרויקט. סך השימוש היום והתוצאות יישמרו.`);
  const resetReason = available < minimum
    ? t("The remaining limits do not allow another check.", "המגבלות שנותרו אינן מאפשרות בדיקה נוספת.")
    : t("The project already has all the quota currently available to it.", "כל המכסה הזמינה לפרויקט כבר פתוחה.");
  return el("section", {class:"learning-cohort personal-learning-quota", "data-personal-quota":""},
    el("h4", {}, title),
    el("div", {class:"personal-learning-meter-label"},
      el("span", {}, t("Reserved in this project", "משוריינים בפרויקט")), ratio(project.reserved, project.limit)),
    meter(title, project.reserved, project.limit),
    facts([
      [t("Available for this project", "זמינים לפרויקט"), format(availableNow)],
      [t("Available in shared quota", "יתרה במכסה המשותפת"),
        t(`${format(sharedAvailable)} of ${format(cluster.limit)}`, `${format(sharedAvailable)} מתוך ${format(cluster.limit)}`)],
      [t("Total reserved today", "סך הטוקנים ששוריינו היום"), format(project.lifetime_reserved ?? project.reserved)],
      [t("Automatic reset", "איפוס אוטומטי"), resetAt
        ? new Date(resetAt).toLocaleString(document.documentElement.lang, {dateStyle:"short", timeStyle:"short"}) : "—"],
    ]),
    reset ? el("details", {class:"note", open, "data-personal-quota-reset":""},
      el("summary", {}, t("Reset project quota", "איפוס המכסה האישית")),
      confirmAction(resetDescription, t("Confirm quota reset", "אישור איפוס המכסה"), "personal-quota-reset",
        "/reset-quota", {epoch:project.epoch, reserved:project.reserved}))
      : el("p", {class:"muted"}, resetReason));
}

function progressCard(row) {
  const title = t("Experiment progress", "התקדמות הניסוי");
  if (!row?.phases?.length) return el("section", {class:"learning-cohort"},
    el("h4", {}, title), el("p", {class:"muted"}, t("No checks recorded yet.", "עדיין אין בדיקות מתועדות.")));
  const stage = row.phases.find(phase => phase.status !== "succeeded")?.stage ?? row.phases.at(-1).stage;
  const baseline = row.phases.find(p => p.stage === stage && p.arm === "baseline");
  const candidate = row.phases.find(p => p.stage === stage && p.arm === "candidate");
  const totals = row.paired_progress?.find(item => item.stage === stage) ?? row.metrics?.[stage];
  const pairs = (row.observations ?? []).filter(item => item.phase === stage &&
    item.baseline?.outcome === "answered" && item.candidate?.outcome === "answered");
  const complete = totals?.paired ?? pairs.length;
  const baselinePassed = totals?.baseline_passed ?? pairs.filter(item => item.baseline.passed).length;
  const candidatePassed = totals?.candidate_passed ?? pairs.filter(item => item.candidate.passed).length;
  const target = totals?.total ?? baseline?.total ?? candidate?.total ?? 0;
  const stageName = stages[stage] ? t(...stages[stage]) : stage;
  const progressLabel = totals ? t("Paired cases completed", "זוגות שהושלמו") : t("Recent paired cases recorded", "זוגות אחרונים שנשמרו");
  const unit = t("tokens", "טוקנים");
  const seconds = t("s", "שנ׳");
  const receiptFacts = pairs.length ? [
    ["baseline", t("Latest baseline usage", "שימוש בגרסת הבסיס בזוג האחרון")],
    ["candidate", t("Latest candidate usage", "שימוש במועמד בזוג האחרון")],
  ].map(([arm, label]) => {
    const reading = pairs.at(-1)[arm];
    const duration = reading.execution_ms != null ? format(reading.execution_ms / 1000) + " " + seconds : null;
    const tokens = reading.measured_tokens != null ? format(reading.measured_tokens) + " " + unit : null;
    return [label, [tokens, duration].filter(Boolean).join(" · ") || "—"];
  }) : [];
  return el("section", {class:"learning-cohort personal-learning-progress", "data-personal-progress":""},
    el("h4", {}, title),
    el("div", {class:"personal-learning-meter-label"}, el("strong", {}, stageName), ratio(complete, target)),
    meter(progressLabel, complete, target),
    el("p", {class:"muted"}, progressLabel),
    el("div", {class:"personal-learning-scores"},
      el("div", {}, el("span", {}, t("Baseline passed", "גרסת הבסיס עברה")), el("strong", {}, ratio(baselinePassed, complete))),
      el("div", {}, el("span", {}, t("Candidate passed", "המועמד עבר")), el("strong", {}, ratio(candidatePassed, complete)))),
    receiptFacts.length ? facts(receiptFacts) : null);
}

export function personalLearning(data, update, confirmAction, resetOpen) {
  const {personal_control: control, policy, budget, experiments} = data;
  const [en, he] = states[control.status] ?? states.idle;
  const status = t(en, he);
  const quotaReason = control.reason === "shared_quota"
    ? t("Another check needs more room under the shared or ordinary token limit.", "בדיקה נוספת דורשת מקום במכסה המשותפת או בתקרת הטוקנים הרגילה.")
    : null;
  const stateClass = control.status === "running" ? "running" : control.status === "waiting_quota" ? "queued" : "";
  const toggle = button(control.enabled ? t("Turn learning off", "כיבוי הלמידה") : t("Turn learning on", "הפעלת הלמידה"),
    event => update(event.currentTarget, "PATCH", {generation: policy.generation, enabled: !control.enabled}, "/personal-control"),
    control.enabled ? "" : "primary");
  toggle.dataset.learningAction = "personal-toggle";
  const explanation = control.enabled
    ? t("The Mac can run checks while it is awake and connected.", "המק יכול להריץ בדיקות כשהוא ער ומחובר.")
    : t("The Mac checks for a start command about once a minute.", "המק בודק אם ביקשת להפעיל בערך פעם בדקה.");
  return el("section", {class:"learning-overview personal-learning", "data-personal-learning":""},
    el("header", {class:"personal-learning-header"},
      el("div", {},
        el("h3", {}, t("My learning", "הלמידה שלי")),
        el("div", {class:"learning-heading"}, el("span", {class:"badge " + stateClass, role:"status"}, status),
          el("bdi", {}, control.model ?? "qwen2.5:7b"))),
      toggle),
    el("p", {class:"muted"}, quotaReason ?? explanation),
    control.last_check_at ? el("p", {class:"muted"},
      t("Last Mac check", "בדיקה אחרונה מהמק"), " · ",
      el("time", {datetime:control.last_check_at}, new Date(control.last_check_at).toLocaleString(document.documentElement.lang))) : null,
    el("div", {class:"learning-comparisons"},
      quotaCard(budget, control, confirmAction, resetOpen),
      progressCard(experiments.find(row => row.state === "running") ?? experiments[0])));
}
