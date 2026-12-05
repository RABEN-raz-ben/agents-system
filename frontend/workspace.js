import { api, badge, safe, t } from "./app.js";
import { goalComposer, projectPicker } from "./workspace-goal.js";
import { actions, button, el, facts, panel } from "./dom.js";

const route = encodeURIComponent;
const mute = (en, he) => el("p", { class: "muted" }, t(en, he));
const waiting = () => mute("Loading…", "בטעינה…");
const unavailable = () => mute("Could not load this section.", "טעינת האזור נכשלה.");
const locale = () => document.documentElement.lang;
const number = (value) => new Intl.NumberFormat(locale()).format(value);
const show = (node, fragments) => node.replaceChildren(...fragments.filter(Boolean));

function timestamp(value) {
  const date = Date.parse(value);
  return Number.isFinite(date)
    ? el("time", { class: "muted", datetime: value }, new Intl.DateTimeFormat(locale(), {
      dateStyle: "medium", timeStyle: "short",
    }).format(date))
    : null;
}

function datedEntry({ title, created, status, open }) {
  return el("li", { class: "workspace-entry" }, el("button", { type: "button", onclick: open },
    el("span", { class: "crop", dir: "auto" }, title),
    el("span", { class: "workspace-entry-meta" }, status, timestamp(created))));
}

function composeStatus(components) {
  if (!components) return null;
  const statuses = {
    listed: t("Installed; inference not checked", "מותקן; ההיסק לא נבדק"),
    missing: t("Selected model not found; choose an installed model", "המודל הנבחר חסר; בחרו מודל מותקן"),
    unreachable: t("Model service unavailable; check its connection", "המודל לא זמין. בדקו ששירות המודל פועל."),
    simulated: t("Explicit simulation", "מצב הדמיה"),
    invalid_routing: t("Check routes and fallback; this profile expects a local model", "בדקו ניתוב וחלופה; הפרופיל דורש מודל מקומי"),
    not_local: t("No local model configured", "לא הוגדר מודל מקומי"),
  };
  const off = t("Not started by Compose", "לא הופעל");
  const shared = {
    connected: t("Connected to Shared Relay", "מחובר לפרויקט המשותף"),
    not_connected: t("Not connected. Open Shared Relay to check access.",
      "לא מחובר לפרויקט המשותף. פתחו את ״ריליי משותף״ כדי לבדוק גישה."),
    not_configured: t("Shared Relay not configured", "לא הוגדר פרויקט משותף"),
    see_admin: t("Ask an administrator to check the connection", "בקשו ממנהל המערכת לבדוק את החיבור"),
  };
  return facts([
    [t("Selected model", "מודל נבחר"), components.model.name || "—"],
    [t("Model service", "שירות מודל"), statuses[components.model.status] || "—"],
    [t("Isolated execution", "ביצוע מבודד"), off],
    [t("Learning / Worker", "למידה / וורקר"), off],
    [t("Shared Relay", "ריליי משותף"), shared[components.shared] || "—"],
  ]);
}

function healthBox(readiness, metrics, session) {
  const queue = readiness?.scheduler;
  const ready = queue?.ready === true;
  const provider = session.models.provider;
  return [
    el("div", { class: "workspace-heading" },
      el("span", { class: "badge " + (ready ? "completed" : "failed") },
        ready ? (readiness?.compose ? t("Relay is open", "Relay פתוח") : t("Scheduler ready", "מתזמן זמין"))
          : t("Scheduler unavailable", "המתזמן אינו זמין")),
      el("span", { class: "code break", dir: "ltr" }, provider, " / ", session.models.models[provider] || "—")),
    provider === "mock" ? mute("Inference is simulated.", "הסקת המודל מדומה.") : null,
    facts([
      [t("Running", "בביצוע"), queue?.running ?? "—"],
      [t("Queued", "בתור"), queue?.queued ?? "—"],
      [t("Active limit", "מגבלת משימות פעילות"), queue?.active_limit ?? session.limits.max_active],
      [t("Process peak memory", "שיא זיכרון התהליך"),
        metrics?.process_peak_rss_mib == null ? "—" : `${number(metrics.process_peak_rss_mib)} MiB`],
    ]),
    composeStatus(readiness?.compose),
    ready && !metrics ? mute("Process metrics are unavailable.", "מדדי התהליך אינם זמינים.") : null,
  ];
}

function recentWork(tasks, conversations, canConverse, choose) {
  const jobs = tasks?.items;
  const usage = jobs?.map((item) => item.usage).filter((item) => Number.isFinite(item?.total_tokens)) || [];
  const tokens = usage.reduce((sum, item) => sum + item.total_tokens, 0);
  const elapsed = usage.map((item) => item.elapsed_ms).filter(Number.isFinite);
  const mean = elapsed.length ? elapsed.reduce((sum, value) => sum + value, 0) / elapsed.length : null;
  const costs = usage.map((item) => item.cost_usd).filter(Number.isFinite);
  const cost = costs.length ? new Intl.NumberFormat(locale(), {
    style: "currency", currency: "USD", maximumFractionDigits: 8,
  }).format(costs.reduce((sum, value) => sum + value, 0)) : "—";
  const taskRows = jobs?.map((item) => datedEntry({
    title: item.prompt, created: item.updated_at, status: badge(item.status), open: () => choose("tasks", item.id),
  }));
  const conversationRows = conversations?.map((item) => datedEntry({
    title: item.title, created: item.updated_at, open: () => choose("conversations", item.id),
  }));
  return [
    el("h3", {}, t("Tasks", "משימות")),
    !jobs ? unavailable()
      : jobs.length ? el("ul", { class: "workspace-entries", "aria-label": t("Recent tasks", "משימות אחרונות") }, taskRows)
        : mute("No task activity in this project.", "אין פעילות משימות בפרויקט הזה."),
    canConverse ? el("h3", {}, t("Conversations", "שיחות")) : null,
    canConverse && (!conversations ? unavailable()
      : conversations.length ? el("ul", { class: "workspace-entries", "aria-label": t("Recent conversations", "שיחות אחרונות") },
        conversationRows) : mute("No conversations in this project.", "אין שיחות בפרויקט הזה.")),
    usage.length ? facts([
      [t("Recorded tokens in these tasks", "טוקנים שתועדו במשימות האלה"), number(tokens)],
      [t("Mean recorded task elapsed", "משך משימה ממוצע שתועד"), mean == null ? "—" : `${number(Math.round(mean))} ms`],
      [t("Reported cost of these tasks", "עלות מדווחת של המשימות האלה"), cost],
    ]) : null,
  ];
}

function inbox(fileApprovals, integration, hasIntegrations, choose) {
  const pending = (records) => records?.filter((item) => item.status === "pending" &&
    (!item.expires_at || Date.parse(item.expires_at) > Date.now())).length;
  return [
    facts([
      [t("File deletion requests", "בקשות למחיקת קבצים"), pending(fileApprovals) ?? "—"],
      ...(hasIntegrations ? [[t("Integration requests", "בקשות אינטגרציה"), pending(integration?.approvals) ?? "—"]] : []),
    ]),
    actions(
      button(t("Review file approvals", "בדיקת אישורי קבצים"), () => choose("operations", "approvals")),
      hasIntegrations ? button(t("Review integration approvals", "בדיקת אישורי אינטגרציה"), () => choose("integrations")) : null,
    ),
  ];
}

function schedules(record, choose, projectKnown) {
  if (!record) return [projectKnown === false
    ? mute("Save the project to create scheduled workflows.", "יש לשמור את הפרויקט כדי ליצור תהליכים מתוזמנים.")
    : unavailable()];
  const enabled = record.items.filter((item) => item.status === "enabled");
  const next = enabled.map((item) => Date.parse(item.next_due)).filter(Number.isFinite).sort((a, b) => a - b)[0];
  return [
    facts([
      [t("Background execution", "הרצה ברקע"), record.enabled && !record.environment_disabled
        ? t("Enabled", "פעילה") : t("Paused", "מושהית")],
      [t("Enabled workflows", "תהליכים פעילים"), enabled.length],
      [t("Next time trigger", "מועד ההפעלה הבא"), next == null ? "—" : timestamp(new Date(next).toISOString()).textContent],
    ]),
    button(t("Manage scheduled workflows", "ניהול תהליכים מתוזמנים"), () => choose("automations")),
  ];
}

function improvementReviews(record) {
  if (!record) return [unavailable()];
  if (!record.configured) return [mute("The local review store is unavailable.", "מאגר הבדיקות המקומי אינו זמין.")];
  if (!record.items.length) return [mute("No lab proposals to review.", "אין הצעות מעבדה לבדיקה.")];
  const rows = record.items.slice(0, 5).map((item) => el("li", { class: "workspace-review" },
    el("div", { class: "workspace-heading" },
      el("bdi", { class: "code break" }, item.recipe),
      el("span", { class: "badge " + (item.state === "review" ? "queued" : "failed") }, item.state === "review"
        ? t("Needs review", "נדרשת בדיקה") : t("Rejected", "נדחתה"))),
    facts([
      [t("Baseline", "גרסת בסיס"), `${item.baseline}/${item.cohort}`],
      [t("Candidate", "גרסה מועמדת"), `${item.candidate}/${item.cohort}`],
      [t("Regressions", "נסיגות"), item.regressions],
      [t("Experiment ID", "מזהה ניסוי"), item.experiment],
    ]), timestamp(item.created_at)));
  return [el("ul", { class: "workspace-entries" }, rows),
    mute("Inspect artifacts and record decisions with the host lab tools.",
      "בדיקת תוצרי המעבדה ותיעוד החלטות מתבצעים בכלי המעבדה במחשב המארח.")];
}

function insightsPanel(info) {
  if (!info) return [unavailable()];
  const samples = [[t("Tasks", "משימות"), info.tasks], [t("Conversation runs", "הרצות בשיחות"), info.conversation_runs]];
  return [
    mute(`Up to ${info.sample_limit} recent runs per source, including runs from ${info.threads_sampled} sampled conversations.`,
      `עד ${info.sample_limit} הרצות אחרונות מכל מקור, כולל הרצות מתוך ${info.threads_sampled} שיחות שנדגמו.`),
    ...samples.map(([title, row]) => el("details", {},
      el("summary", {}, title, " · ", number(row.sampled)), facts([
        [t("Completed", "הושלמו"), row.completed], [t("Failed", "נכשלו"), row.failed],
        [t("Interrupted", "נקטעו"), row.interrupted], [t("Cancelled", "בוטלו"), row.cancelled],
        [t("Active", "פעילות"), row.active], [t("Runs with recorded usage", "הרצות עם נתוני שימוש"), row.usage_records],
        [t("Recorded tokens", "טוקנים שתועדו"), row.total_tokens == null ? "—" : number(row.total_tokens)],
        [t("Runs with reported cost", "הרצות עם דיווח עלות"), row.cost_records],
        [t("Reported cost (USD)", "עלות מדווחת בדולר"), row.cost_usd == null ? "—" : row.cost_usd],
        [t("Calls with uncertain outcome", "קריאות שתוצאתן אינה ודאית"), row.uncertain_calls],
        [t("Runs with recorded duration", "הרצות עם משך מתועד"), row.elapsed_records],
        [t("Median recorded duration", "חציון משך ההרצות המתועדות"), row.median_elapsed_ms == null ? "—" : number(row.median_elapsed_ms) + " ms"],
      ]))),
  ];
}

export function workspacePage(view, { session, project, choose, chooseProject, draft }) {
  const lifecycle = new AbortController();
  const signal = lifecycle.signal;
  const canWrite = session.role !== "viewer";
  const has = (feature) => canWrite && session.features?.[feature];
  const canConverse = has("conversations");
  const canIntegrate = has("integrations");
  const canSchedule = has("automations");
  const canMeasure = has("project_insights");
  const canReview = session.role === "admin" && session.features?.lab_reviews;
  const base = "projects/" + route(project);
  const get = async (path) => path ? api(path, "GET", undefined, signal).catch(() => null) : null;
  const label = el("h2", { dir: "auto", "data-workspace-project": project }, project);
  const part = () => el("div", {}, waiting());
  const health = part(), work = part(), review = part(), automation = part(), lab = part();
  const insight = part(), goal = el("div", {});
  const picker = canConverse ? projectPicker(project, chooseProject, choose, signal) : null;
  const goalForm = canConverse ? goalComposer(project, session.features, draft, choose, signal) : null;
  let pending = false;
  const refresh = button(t("Refresh workspace", "רענון סביבת העבודה"), safe(async () => {
    if (pending) return;
    pending = true;
    refresh.disabled = true;
    grid.setAttribute("aria-busy", "true");
    try {
      const selectedProject = picker ? picker.selection() : Promise.resolve({ record: null, known: null });
      selectedProject.then(selection => {
        if (signal.aborted) return;
        label.textContent = selection.record?.title || project;
        if (canConverse && selection.known && goal.firstChild !== goalForm) show(goal, [goalForm]);
        if (canConverse && !selection.known) show(goal, [selection.known === false
          ? mute("Save this project in Conversations to start a goal.", "כדי להתחיל משימה יש לשמור את הפרויקט בשיחות.")
          : unavailable()]);
      });
      const scoped = (path) => selectedProject.then(({ known }) => known ? get(base + path) : null);
      const healthData = Promise.all([get("readiness?components=true"), get("metrics")]);
      const conversationsData = canConverse ? selectedProject.then(({ known }) => {
        if (known === false) return [];
        return known ? get(base + "/conversations?limit=4") : null;
      }) : null;
      const workData = Promise.all([get(base + "/history?limit=4"), conversationsData]);
      const fileData = get(canWrite && "approvals?project=" + route(project));
      const integrationData = canIntegrate && scoped("/integrations");
      const scheduleData = canSchedule && scoped("/automations");
      const labData = get(canReview && "lab/reviews");
      const [selection, [ready, metrics], [tasks, conversations], files, integrations, scheduled, proposals, measurements] = await Promise.all([
        selectedProject, healthData, workData, fileData, integrationData, scheduleData, labData, canMeasure && scoped("/insights"),
      ]);
      if (signal.aborted) return;
      if (canMeasure) show(insight, insightsPanel(measurements));
      show(health, healthBox(ready, metrics, session));
      show(work, recentWork(tasks, conversations, canConverse, choose));
      if (canWrite) show(review, inbox(files, integrations, canIntegrate, choose));
      if (canSchedule) show(automation, schedules(scheduled, choose, selection.known));
      if (canReview) show(lab, [...improvementReviews(proposals),session.features?.lab_dashboard
        ? button(t("Open laboratory dashboard","פתיחת לוח המעבדה"),()=>choose("laboratory")) : null]);
    } finally {
      pending = false;
      refresh.disabled = false;
      grid.removeAttribute("aria-busy");
    }
  }));
  const open = (name, en, he, target) => button(t(en, he), () => choose(name, target));
  const grid = el("div", { class: "workspace-grid" },
    canWrite ? panel(t("Approval inbox", "תיבת אישורים"), review) : null,
    panel(t("Recent project work", "פעילות אחרונה בפרויקט"), work),
    canMeasure ? panel(t("Project analytics", "ניתוח פעילות הפרויקט"), insight) : null,
    canSchedule ? panel(t("Scheduled work", "עבודה מתוזמנת"), automation) : null,
    canReview ? panel(t("Improvement reviews", "בדיקת הצעות שיפור"), lab) : null,
    panel(t("Runtime health", "זמינות המערכת"), health));
  const intro = el("section", { class: "panel workspace-intro" },
    el("div", { class: "workspace-heading" }, label, refresh), picker?.node, goal);
  const shortcuts = el("nav", { class: "actions workspace-shortcuts", "aria-label": t("Workspace shortcuts", "קיצורי דרך בסביבת העבודה") },
      canConverse ? open("conversations", "Open conversations", "פתיחת שיחות") : null,
      open("tasks", "Open task desk", "פתיחת שולחן המשימות"),
      canWrite ? open("knowledge", "Open project knowledge", "פתיחת מאגר הידע בפרויקט") : null,
      has("engineering") ? open("tools", "Browse source files", "עיון בקובצי המקור", "source") : null,
      has("engineering") ? open("tools", "Open sandbox terminal", "פתיחת מסוף הסביבה המבודדת", "terminal") : null,
      has("engineering") ? open("tools", "Export source artifacts", "ייצוא תוצרי קוד המקור", "artifacts") : null,
      has("application") ? open("tools", "Manage application previews", "ניהול תצוגות היישום", "preview") : null,
      has("skills") ? open("skills", "Find reviewed skills", "חיפוש מיומנויות מאושרות") : null,
      open("operations", "Inspect model settings", "בדיקת הגדרות המודל", "models"),
      canIntegrate ? open("research", "Start research", "התחלת מחקר") : null,
      open("operations", "Open runtime controls", "פתיחת בקרות תפעול"));
  view.append(el("div", { class: "workspace-home" }, intro, grid, shortcuts));
  refresh.click();
  return () => lifecycle.abort();
}
