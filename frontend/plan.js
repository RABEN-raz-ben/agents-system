import { el } from "./dom.js";
import { t } from "./app.js";
import { agentName } from "./activity.js";
import { engineeringDelivery, engineeringFailure } from "./engineering.js";

// These strings are emitted by the planner and verifier. Free-form text remains verbatim.
const builtInText = new Map([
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
  if (["arithmetic", "synthesis-anchors", "sandbox", "delivery"].includes(row.id))
    return localizeBuiltIn(row.description);
  return row.description;
}

export const modeLabels = () => ({
  auto: t("Automatic", "אוטומטי"),
  direct: t("Direct response", "תשובה ישירה"),
  specialist: t("Single specialist", "סוכן מומחה יחיד"),
  multi_agent: t("Multi-agent", "שיתוף פעולה בין סוכנים"),
  workflow: t("Multi-stage workflow", "תהליך רב־שלבי"),
  engineering: t("Software engineering", "הנדסת תוכנה"),
  repository: t("Repository engineering", "הנדסת מאגר קוד"),
  application: t("Managed application", "יישום מנוהל"),
  skill: t("Reviewed skill", "מיומנות מאושרת"),
});

export function availableModes(features) {
  return Object.entries(modeLabels()).filter(([value]) => {
    if (value === "skill") return features?.skills;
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
    if (step.checkpoint != null) states.set(id, "completed");
  }
  return states;
}

function checks(plan, review) {
  const rows = review?.criteria ?? plan.acceptance_criteria;
  const reviewLabels = {
    passed: t("Checks passed", "הבדיקות עברו"),
    needs_review: t("Needs review", "נדרשת בדיקה"),
    simulated: t("Simulated verification (Mock)", "אימות מדומה (Mock)"),
  };
  const criterionLabels = {
    passed: t("Passed", "עבר"),
    failed: t("Failed", "נכשל"),
    unverified: t("Unverified", "לא אומת"),
  };
  if (!rows.length && !review) return null;
  return el(
    "section",
    { class: "plan-criteria" },
    el(
      "h3",
      {},
      review
        ? t("Verification", "אימות התוצאה")
        : t("Acceptance criteria", "תנאי קבלה"),
    ),
    review
      ? el(
          "p",
          { class: "plan-mode" },
          reviewLabels[review.status] || review.status,
        )
      : null,
    review?.fallback
      ? el(
          "p",
          { class: "muted" },
          t("Used a fallback answer.", "נעשה שימוש בתשובת גיבוי."),
        )
      : null,
    rows.length
      ? el(
          "ul",
          {},
          rows.map((row) =>
            el(
              "li",
              {},
              el("span", { dir: "auto" }, criterionText(row)),
              row.status
                ? el(
                    "small",
                    { class: "muted", dir: "auto" },
                    criterionLabels[row.status] || row.status,
                    row.detail ? [" · ", localizeBuiltIn(row.detail)] : null,
                  )
                : null,
              row.added?.length
                ? el(
                    "small",
                    { dir: "auto" },
                    t("Unsupported in answer", "ללא ביסוס בתשובה"),
                    " · ",
                    el("bdi", {}, row.added.join(", ")),
                  )
                : null,
              row.omitted?.length
                ? el(
                    "small",
                    { dir: "auto" },
                    t("Missing from answer", "חסר בתשובה"),
                    " · ",
                    el("bdi", {}, row.omitted.join(", ")),
                  )
                : null,
            ),
          ),
        )
      : null,
  );
}

function evidence(sources, open) {
  if (!sources?.length) return null;
  return el(
    "details",
    { class: "plan-evidence", open },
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
            : t("Project note", "הערת פרויקט"),
          " · ",
          el("bdi", {}, item.id),
          item.truncated ? t(" · Excerpt", " · קטע") : null,
        ),
        el("pre", { class: "report", dir: "auto" }, item.text),
      ),
    ),
  );
}

export function executionPlan(run, events, agents, evidenceOpen) {
  if (!run.plan)
    return el(
      "p",
      { class: "muted" },
      t("No plan recorded yet.", "עדיין לא נשמרה תוכנית."),
    );

  const { plan } = run;
  const states = nodeStates(run, events);
  const completed = plan.nodes.filter(
    (node) => states.get(node.id) === "completed",
  ).length;
  const named = new Map(
    plan.nodes.map((node, index) => [node.id, String(index + 1)]),
  );
  const stepLabels = {
    started: t("Running", "בביצוע"),
    completed: t("Done", "הושלם"),
    retry: t("Retrying", "מנסה שוב"),
    failed: t("Failed", "נכשל"),
    cancelled: t("Stopped", "נעצר"),
    interrupted: t("Interrupted", "נקטע"),
  };
  return el(
    "div",
    { class: "plan-content" },
    el("p", { class: "plan-mode" }, modeLabels()[run.strategy] || modeLabels()[plan.mode] || plan.mode),
    plan.rationale
      ? el("p", { class: "muted", dir: "auto" }, rationaleText(plan.rationale))
      : null,
    el(
      "div",
      { class: "plan-progress" },
      el("progress", {
        max: plan.nodes.length,
        value: completed,
        "aria-label": t("Plan completion", "התקדמות התוכנית"),
      }),
      el("small", { class: "time" }, `${completed} / ${plan.nodes.length}`),
    ),
    el(
      "ol",
      { class: "plan-steps", "aria-label": t("Plan steps", "שלבי התוכנית") },
      plan.nodes.map((node) => {
        const agent = agentName(node.agent, agents, t);
        const status = states.get(node.id);
        const label =
          status === "started" && !["queued", "running"].includes(run.status)
            ? stepLabels[run.status]
            : stepLabels[status];
        return el(
          "li",
          {},
          el(
            "div",
            { class: "plan-step-heading" },
            el("strong", { dir: "auto" }, agent),
            el("small", { class: "muted" }, label || t("Pending", "ממתין")),
          ),
          el("p", { dir: "auto" }, localizeBuiltIn(node.objective)),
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
        );
      }),
    ),
    checks(plan, run.result?.verification),
    engineeringFailure(events),
    engineeringDelivery(run.result),
    evidence(run.result?.sources, evidenceOpen),
  );
}
