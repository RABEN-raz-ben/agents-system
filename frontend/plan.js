import { plannedTeam } from "./strength.js";
import { el } from "./dom.js";
import { t } from "./app.js";
import { agentName } from "./activity.js";
import { engineeringDelivery, engineeringFailure } from "./engineering.js";

// These strings are emitted by the planner and verifier. Free-form text remains verbatim.
const builtInText = new Map([
  ["Select the next repository action from observed evidence.", "פעולת הקוד הבאה תיבחר לפי הממצאים שנאספו במאגר."],
  ["Execute the enabled local workflow selected for this request.", "הפעלת המיומנות המקומית שנבחרה לבקשה."],
  ["Design and verify a managed application for administrator review.", "תכנון ובדיקה של יישום מנוהל לקראת סקירת מנהל המערכת."],
  ["Pass the protected project tests.", "לעבור את בדיקות הפרויקט המוגנות."],
  ["Complete the pinned workflow.", "להשלים את כל שלבי המיומנות בגרסה שנבחרה."],
  ["Pass the declared application cases.", "לעבור את הבדיקות שהוגדרו ליישום."],
  ["Design, build, verify and deliver in a private sandbox.", "תכנון, בנייה, אימות ומסירה בסביבה מבודדת."],
  ["Analyze the project and design the application.", "ניתוח הפרויקט ותכנון היישום."],
  ["Propose revision-bound source changes.", "הצעת שינויים לפי גרסת קובצי המקור."],
  ["Build, run and test the candidate in isolated environments.", "בנייה, הרצה ובדיקה בסביבות מבודדות."],
  ["Publish verified source and a local preview when available.", "מסירת הקוד המאומת ותצוגה מקומית כשהיא זמינה."],
  ["The broker records successful supported commands and browser checks.", "מתווך הביצוע מתעד פקודות ובדיקות דפדפן שהצליחו."],
  ["Deliver the exact source snapshot verified by the broker.", "מסירת אותו עותק קוד שאומת על ידי מתווך הביצוע."],
  [
    "One response handles this goal within the available resources.",
    "אפשר לענות לבקשה בתשובה אחת במסגרת המשאבים הזמינים.",
  ],
  ["One specialist handles the requested work.", "סוכן מומחה אחד מטפל בבקשה."],
  [
    "Independent specialists produce evidence before synthesis.",
    "סוכנים מומחים עובדים במקביל ומעבירים את הממצאים לסיכום.",
  ],
  [
    "Specialists work in sequence before synthesis.",
    "הסוכנים המומחים עובדים לפי סדר השלבים, ואז המנהל מסכם את הממצאים.",
  ],
  ["Synthesize the supported workflow evidence.", "סכם את הממצאים שיש להם ביסוס."],
  ["A required contribution failed.", "שלב נדרש נכשל."],
  ["Adaptive planning could not construct an admissible graph.", "התכנון האדפטיבי לא מצא תוכנית שעומדת במגבלות."],
  ["No admissible step can advance the workflow.", "אין שלב מורשה שיכול לקדם את התוכנית."],
  ["Answer the current request.", "ענה לבקשה הנוכחית."],
  [
    "Address the goal using your specialty.",
    "טפל בבקשה לפי תחום המומחיות שלך.",
  ],
  [
    "Review the earlier work against the requested outcome and identify corrections.",
    "בדוק אם העבודה הקודמת עומדת בדרישות וסמן תיקונים נדרשים.",
  ],
  [
    "Synthesize and attribute the specialist evidence.",
    "סכם את ממצאי הסוכנים המומחים וציין את מקורם.",
  ],
  [
    "Check the result of the stated arithmetic expression.",
    "בדוק את תוצאת הביטוי החשבוני שצוין.",
  ],
  [
    "Check delegated numeric claims and references.",
    "בדוק את הנתונים המספריים ואת ההפניות שהציגו הסוכנים.",
  ],
  ["The model found evidence in the answer.", "המודל מצא ביסוס בתשובה."],
  [
    "The model found a missing requirement.",
    "המודל מצא דרישה שהתשובה לא מילאה.",
  ],
  ["This criterion still needs review.", "תנאי זה עדיין דורש בדיקה."],
  ["Exact text present.", "הטקסט המדויק מופיע בתשובה."],
  ["Exact text absent.", "הטקסט המדויק חסר בתשובה."],
  [
    "The exact rational result appears in the answer.",
    "התוצאה המדויקת מופיעה בתשובה.",
  ],
  [
    "The expected exact result is absent.",
    "התוצאה המדויקת הצפויה חסרה בתשובה.",
  ],
  [
    "Checked against the goal and recorded evidence.",
    "הבדיקה התבססה על הבקשה ועל הממצאים שנשמרו.",
  ],
]);

function localizeBuiltIn(message) {
  return t(message, builtInText.get(message) ?? message);
}

function rationaleText(message) {
  const prefix =
    "Available model and execution capacity reduced the requested delegation. ";
  const remaining = message.slice(prefix.length);
  if (message.startsWith(prefix) && builtInText.has(remaining))
    return (
      t(prefix, "מגבלות המודל והביצוע צמצמו את חלוקת העבודה בין הסוכנים. ") +
      localizeBuiltIn(remaining)
    );
  return localizeBuiltIn(message);
}

function criterionText(row) {
  const prefix = "Preserve exact text: ";
  if (row.id.startsWith("literal-") && row.description.startsWith(prefix))
    return [
      t(prefix, "שמור על הטקסט המדויק: "),
      el("bdi", {}, row.description.slice(prefix.length)),
    ];
  if (["arithmetic", "synthesis-anchors", "sandbox", "delivery", "original-checks", "reviewed-steps", "application-checks"].includes(row.id))
    return localizeBuiltIn(row.description);
  return row.description;
}

export const modeLabels = () => ({
  auto: t("Automatic", "אוטומטי"),
  direct: t("Direct response", "תשובה ישירה"),
  specialist: t("Single specialist", "סוכן מומחה יחיד"),
  multi_agent: t("Multi-agent", "שיתוף פעולה בין סוכנים"),
  workflow: t("Multi-stage workflow", "תהליך רב־שלבי"),
  dynamic: t("Adaptive workflow", "תהליך אדפטיבי"),
  engineering: t("Software engineering", "הנדסת תוכנה"),
  repository: t("Repository engineering", "הנדסת מאגר קוד"),
  application: t("Managed application", "יישום מנוהל"),
  engineering_consult: t("Engineering consultation (read-only)", "ייעוץ הנדסי (קריאה בלבד)"),
  repository_inspect: t("Inspect repository (read-only)", "חקירת מאגר קוד (קריאה בלבד)"),
  skill: t("Reviewed skill", "מיומנות מאושרת"),
});

export function availableModes(features) {
  return Object.entries(modeLabels()).filter(([value]) => {
    if (value === "skill" || value === "engineering_consult") return features?.skills;
    if (value === "repository_inspect") return features?.repository;
    return !["engineering", "repository", "application"].includes(value) || features?.[value];
  });
}

const stageLabels = () => ({
  understand: t("Understanding", "הבנת הבקשה"),
  plan: t("Planning", "תכנון"),
  act: t("Executing", "ביצוע"),
  observe: t("Reviewing outputs", "סקירת התוצרים"),
  verify: t("Verifying", "אימות"),
  correct: t("Correcting", "תיקון"),
  complete: t("Finalizing", "סיום"),
});

export function currentStage(events) {
  const stage = events.findLast((event) => event.kind === "run.stage")?.detail
    .stage;
  return stageLabels()[stage] || null;
}

function nodeStates(run, events) {
  const states = new Map();
  for (const { kind, detail } of events) {
    if (kind === "run.status" && detail.status === "queued") states.clear();
    if (kind.startsWith("node.") && detail.node_id)
      states.set(detail.node_id, kind.slice("node.".length));
  }
  for (const [id, step] of Object.entries(run.steps || {})) {
    if (["repository", "application", "skill"].includes(id) && run.strategy === id) {
      states.set(id, run.status === "running" ? "started" : run.status);
      continue;
    }
    if (step.checkpoint != null)
      states.set(id, step.checkpoint.workflow_outcome || "completed");
  }
  return states;
}

export function verificationSummary(review, compact = true) {
  if (!review) return "";
  if (review === "advisory") return t("Read-only advice", "ייעוץ בקריאה בלבד");
  if (review === "prepared") return t("Ready for review", "מוכן לסקירה");
  if (review === "needs_clarification") return t("Needs clarification", "דרושה הבהרה");
  if (review.status === "source_references_checked") return t("Sources checked", "המקורות נבדקו");
  if (review.status === "simulated") return compact ? t("Simulated checks", "אימות מדומה")
    : t("Simulated verification (Mock)", "אימות מדומה (Mock)");
  if (review.status === "passed") return t("Checks passed", "הבדיקות עברו");
  if (review.status !== "needs_review") return review.status;

  const rows = review.criteria ?? [];
  const failed = rows.filter((row) => row.status === "failed").length;
  const unverified = rows.filter((row) => row.status === "unverified").length;
  const counts = [];
  if (failed) {
    const label = failed === 1 ? t("1 failed check", "בדיקה אחת נכשלה")
      : t(`${failed} failed checks`, `${failed} בדיקות נכשלו`);
    counts.push(compact ? t(`${failed} failed`, failed === 1 ? "בדיקה נכשלה" : `${failed} נכשלו`) : label);
  }
  if (unverified) {
    const label = unverified === 1 ? t("1 criterion awaiting review", "תנאי אחד ממתין לבדיקה")
      : t(`${unverified} criteria awaiting review`, `${unverified} תנאים ממתינים לבדיקה`);
    counts.push(compact ? t(`${unverified} awaiting review`,
      unverified === 1 ? "תנאי לבדיקה" : `${unverified} תנאים לבדיקה`) : label);
  }
  return counts.join(" · ") || t("Needs review", "נדרשת בדיקה");
}

function checks(plan, review) {
  if (typeof review === "string") return null;
  const rows = review?.criteria ?? plan.acceptance_criteria;
  if (!rows.length && !review) return null;
  const criterionLabels = {
    passed: t("Passed", "עבר"),
    failed: t("Failed", "נכשל"),
    unverified: t("Unverified", "לא אומת"),
  };
  const firstStatus = rows[0]?.status;
  const sharedState = rows.length > 1 && Object.hasOwn(criterionLabels, firstStatus) &&
    rows.every((row) => row.status === firstStatus) ? firstStatus : null;
  const pendingNote = "This criterion still needs review.";
  const firstDetail = rows[0]?.detail;
  // Keep case-specific findings on their own rows, even when their text is identical.
  let sharedDetail = null;
  if (rows.length > 1 && builtInText.has(firstDetail) && rows.every((row) => row.detail === firstDetail))
    sharedDetail = firstDetail;
  else if (rows.filter((row) => row.detail === pendingNote).length > 1)
    sharedDetail = pendingNote;
  const title = el("span", { class: "plan-check-title" }, review
    ? t("Verification", "אימות התוצאה") : t("Acceptance criteria", "תנאי קבלה"));
  // A simulated or fallback review can differ from every individual criterion.
  const summaryShowsSharedState = review?.status === "needs_review"
    ? ["unverified", "failed"].includes(sharedState) : review?.status === "passed" && sharedState === "passed";
  let stateNote = null;
  if (sharedState && !summaryShowsSharedState) {
    stateNote = {
      passed: t("All criteria passed.", "כל התנאים עברו את הבדיקה."),
      failed: t("All criteria failed.", "כל התנאים נכשלו בבדיקה."),
      unverified: t("All criteria are unverified.", "כל התנאים ממתינים לאימות."),
    }[sharedState];
  }
  const count = el("span", { class: "plan-check-count" }, review ? verificationSummary(review, false)
    : t(`${rows.length} ${rows.length === 1 ? "criterion" : "criteria"}`,
      rows.length === 1 ? "תנאי אחד" : `${rows.length} תנאים`));
  if (!rows.length && !review.fallback)
    return el("div", { class: "plan-criteria plan-check-empty" }, title, count);
  return el(
    "details",
    { class: "plan-criteria", "data-plan-section": "criteria" },
    el("summary", {}, title, count),
    el("div", { class: "plan-check-body" },
      review?.fallback ? el("p", { class: "muted" },
        t("Used a fallback answer.", "נעשה שימוש בתשובת גיבוי.")) : null,
      stateNote ? el("p", { class: "plan-check-group-note" }, stateNote) : null,
      sharedDetail && !(sharedState === "unverified" && sharedDetail === pendingNote)
        ? el("p", { class: "muted", dir: "auto" }, sharedDetail === pendingNote
        ? t("Unverified criteria still need review.", "התנאים שסומנו כלא מאומתים עדיין דורשים בדיקה.")
        : localizeBuiltIn(sharedDetail)) : null,
      rows.length ? el("ul", { class: "plan-check-list", role: "list", "data-shared-state": sharedState,
        "aria-label": criterionLabels[sharedState] }, rows.map((row) =>
        el("li", { "data-state": row.status || "pending" },
          el("span", { class: "plan-check-description", dir: "auto" }, criterionText(row)),
          row.status && !sharedState ? el("small", { class: "plan-check-state" },
            criterionLabels[row.status] || row.status) : null,
          row.detail && row.detail !== sharedDetail && !(sharedState === "unverified" && row.detail === pendingNote)
            ? el("small", { class: "plan-check-detail", dir: "auto" }, localizeBuiltIn(row.detail)) : null,
          row.added?.length ? el("small", { class: "plan-check-detail" },
            t("Unsupported in answer", "ללא ביסוס בתשובה"), " · ", el("bdi", {}, row.added.join(", "))) : null,
          row.omitted?.length ? el("small", { class: "plan-check-detail" },
            t("Missing from answer", "חסר בתשובה"), " · ", el("bdi", {}, row.omitted.join(", "))) : null,
        ),
      )) : null,
    ),
  );
}

function evidence(sources) {
  if (!sources?.length) return null;
  return el(
    "details",
    { class: "plan-evidence", "data-plan-section": "sources" },
    el(
      "summary",
      {},
      t("Recorded evidence", "ממצאים שנשמרו"),
      ` (${sources.length})`,
    ),
    sources.map((item) =>
      el(
        "section",
        { class: "plan-source" },
        el("h4", { dir: "auto" }, item.title || item.id),
        el(
          "small",
          { class: "muted" },
          item.kind === "worker"
            ? t("Specialist finding", "ממצא של סוכן מומחה")
            : item.kind === "source" ? t("Source excerpt", "קטע מקור") : t("Project note", "הערת פרויקט"),
          " · ",
          el("bdi", {}, item.id),
          item.truncated ? t(" · Excerpt", " · קטע") : null,
        ),
        el("pre", { class: "report", dir: "auto" }, item.text),
      ),
    ),
  );
}

function workflowActivity(run, events) {
  const additions = [];
  const replans = events.filter(event => event.kind === "run.replanned");
  if (run.plan.revision) {
    const reason = replans.at(-1)?.detail.reason;
    additions.push(el("p", { class: "plan-team" },
      t("Revision", "גרסה"), " ", String(run.plan.revision + 1),
      reason ? [" · ", el("bdi", {}, localizeBuiltIn(reason))] : null));
  }
  const calls = events.filter(event => event.kind === "model.call");
  const tokens = calls.reduce((sum, { detail }) =>
    sum + (detail.input_tokens || 0) + (detail.output_tokens || 0), 0);
  const totalCalls = Math.max(run.usage?.calls ?? 0, calls.length);
  const totalTokens = Math.max(run.usage?.total_tokens ?? 0, tokens);
  additions.push(el("p", { class: "plan-team" },
    t("Parallel limit", "מגבלת מקביליות"), " ", String(run.plan.strategy.max_parallel),
    totalCalls ? [" · ", t("Model calls", "קריאות למודל"), " ", String(totalCalls)] : null,
    totalTokens ? [" · ", t("Tokens", "טוקנים"), " ", String(totalTokens)] : null));
  const stalled = events.findLast(event => event.kind === "run.stalled")?.detail.reason;
  if (stalled) additions.push(el("p", { class: "plan-rationale" }, localizeBuiltIn(stalled)));
  return additions;
}

function workflowAssignment(node, run, events, named) {
  if (!node.assignment) return null;
  const kind = {
    contribution: t("Contribution", "תרומה"),
    review: t("Independent review", "ביקורת נפרדת"),
    repair: t("Recovery", "התאוששות"),
  };
  const models = [...new Set(events.filter(({ kind, detail }) =>
    kind === "model.call" && detail.node_id === node.id && detail.model).map(event => event.detail.model))];
  const attempts = Math.max(run.steps?.[node.id]?.attempts ?? 0,
    ...events.filter(({ kind, detail }) => kind === "node.started" && detail.node_id === node.id)
      .map(event => event.detail.attempt ?? 0));
  const when = node.trigger?.outcome === "failure" ? t("Runs if step fails", "מופעל אם השלב נכשל")
    : t("Runs if step succeeds", "מופעל אם השלב מצליח");
  return el("details", { class: "plan-assignment", "data-plan-section": "assignment-" + node.id },
    el("summary", {}, kind[node.purpose]),
    el("p", { dir: "auto" }, node.assignment.reason),
    el("p", {}, t("Expected evidence", "ממצא נדרש"), " · ", el("bdi", {}, node.assignment.success)),
    node.trigger ? el("p", {}, when, " ", el("bdi", {}, named.get(node.trigger.dependency))) : null,
    models.length ? el("p", {}, t("Models", "מודלים"), " · ", el("bdi", { class: "break" }, models.join(", "))) : null,
    el("p", {}, t("Max output tokens", "מגבלת טוקנים לתשובה"), " ", String(node.assignment.max_output_tokens),
      attempts > 1 ? [" · ", t("Attempts", "ניסיונות"), " ", String(attempts)] : null));
}

export function executionPlan(run, events, agents, caps) {
  if (!run.plan)
    return el(
      "p",
      { class: "muted" },
      t("No plan recorded yet.", "עדיין לא נשמרה תוכנית."),
    );

  const { plan } = run;
  const dynamic = plan.mode === "dynamic" && plan.version === 2;
  const states = nodeStates(run, events);
  const completeStates = dynamic ? ["completed", "failed", "skipped"] : ["completed"];
  const completed = plan.nodes.filter(node => completeStates.includes(states.get(node.id))).length;
  const progress = dynamic
    ? t(`${completed} of ${plan.nodes.length} finished`, `${completed} מתוך ${plan.nodes.length} הסתיימו`)
    : t(`${completed} of ${plan.nodes.length} complete`, `${completed} מתוך ${plan.nodes.length} הושלמו`);
  const fallback = run.mode === "dynamic" && !dynamic
    ? events.findLast(event => event.kind === "plan.fallback")?.detail.reason : null;
  const named = new Map(
    plan.nodes.map((node, index) => [node.id, String(index + 1)]),
  );
  const stepLabels = {
    started: t("Running", "בביצוע"),
    completed: t("Done", "הושלם"),
    retry: t("Retrying", "מנסה שוב"),
    failed: t("Failed", "נכשל"),
    skipped: t("Skipped", "דולג"),
    blocked: t("Blocked", "חסום"),
    cancelled: t("Stopped", "נעצר"),
    interrupted: t("Interrupted", "נקטע"),
  };
  return el(
    "div",
    { class: "plan-content" },
    el("div", { class: "plan-intro" },
      el("div", { class: "plan-overview" },
        el("p", { class: "plan-mode" }, modeLabels()[plan.scope?.access === "inspect" ? "repository_inspect" : run.strategy] || modeLabels()[plan.mode] || plan.mode),
        plan.nodes.length > 1 ? el("span", {
          class: "plan-count", role: "progressbar",
          "aria-label": t("Plan completion", "התקדמות התוכנית"),
          "aria-valuemin": 0, "aria-valuenow": completed, "aria-valuemax": plan.nodes.length,
        }, progress) : null,
      ),
      dynamic ? workflowActivity(run, events) : plannedTeam(t, run, caps),
      fallback ? el("p", { class: "plan-rationale" }, localizeBuiltIn(fallback)) : null,
      plan.rationale ? el("p", { class: "plan-rationale", dir: "auto" }, rationaleText(plan.rationale)) : null,
    ),
    el(
      "ol",
      { class: "plan-steps", role: "list", "aria-label": t("Plan steps", "שלבי התוכנית") },
      plan.nodes.map((node, index) => {
        const agent = node.assigned_role || agentName(node.agent, agents, t);
        const status = states.get(node.id);
        const state = status === "started" && !["queued", "running"].includes(run.status)
          ? run.status : status ?? (dynamic && run.error?.code === "workflow_stalled" ? "blocked" : null);
        return el(
          "li",
          { "data-state": state || "pending" },
          el("span", { class: "plan-marker", "aria-hidden": true }),
          el("div", { class: "plan-step-body" },
            el(
              "div",
              { class: "plan-step-heading" },
              el("strong", { dir: "auto" },
                plan.nodes.length > 1 ? [el("bdi", { class: "plan-step-number" }, `${index + 1}.`), " "] : null,
                agent),
              el("small", { class: "plan-step-state" }, stepLabels[state] || t("Pending", "ממתין")),
            ),
            el("p", { class: "plan-objective", dir: "auto" }, localizeBuiltIn(node.objective)),
            node.dependencies.length
              ? el(
                  "small",
                  { class: "muted" },
                  t("Depends on steps", "תלוי בשלבים"),
                  " ",
                  el(
                    "bdi",
                    {},
                    node.dependencies.map((id) => named.get(id) || id).join(", "),
                  ),
                )
              : null,
            node.capabilities.length
              ? el(
                  "ul",
                  {
                    class: "plan-capabilities",
                    "aria-label": t("Capabilities", "יכולות"),
                  },
                  node.capabilities.map((name) => el("li", { dir: "ltr" }, name)),
                )
              : null,
            dynamic ? workflowAssignment(node, run, events, named) : null,
          ),
        );
      }),
    ),
    checks(plan, run.result?.verification),
    engineeringFailure(events),
    engineeringDelivery(run.result),
    run.result?.verification === "advisory" ? null : evidence(run.result?.sources),
  );
}
