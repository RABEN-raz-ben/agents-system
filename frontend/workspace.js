import { api, badge, safe, t } from "./app.js";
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

function healthBox(readiness, metrics, session) {
  const queue = readiness?.scheduler;
  const ready = queue?.ready === true;
  const provider = session.models.provider;
  return [
    el("div", { class: "workspace-heading" },
      el("span", { class: "badge " + (ready ? "completed" : "failed") },
        ready ? t("Scheduler ready", "מתזמן זמין") : t("Scheduler unavailable", "המתזמן אינו זמין")),
      el("span", { class: "code break", dir: "ltr" }, provider, " / ", session.models.models[provider] || "—")),
    provider === "mock" ? mute("Inference is simulated.", "הסקת המודל מדומה.") : null,
    facts([
      [t("Running", "בביצוע"), queue?.running ?? "—"],
      [t("Queued", "בתור"), queue?.queued ?? "—"],
      [t("Active limit", "מגבלת משימות פעילות"), queue?.active_limit ?? session.limits.max_active],
      [t("Process peak memory", "שיא זיכרון התהליך"),
        metrics?.process_peak_rss_mib == null ? "—" : `${number(metrics.process_peak_rss_mib)} MiB`],
    ]),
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
    usage.length ? facts([
      [t("Recorded tokens in these tasks", "טוקנים שתועדו במשימות האלה"), number(tokens)],
      [t("Mean recorded task elapsed", "משך משימה ממוצע שתועד"), mean == null ? "—" : `${number(Math.round(mean))} ms`],
      [t("Reported cost of these tasks", "עלות מדווחת של המשימות האלה"), cost],
    ]) : null,
    canConverse ? el("h3", {}, t("Conversations", "שיחות")) : null,
    canConverse && (!conversations ? unavailable()
      : conversations.length ? el("ul", { class: "workspace-entries", "aria-label": t("Recent conversations", "שיחות אחרונות") },
        conversationRows) : mute("No conversations in this project.", "אין שיחות בפרויקט הזה.")),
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
      button(t("Review file approvals", "בדיקת אישורי קבצים"), () => choose("operations")),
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

export function workspacePage(view, { session, project, choose }) {
  const lifecycle = new AbortController();
  const signal = lifecycle.signal;
  const canWrite = session.role !== "viewer";
  const has = (feature) => canWrite && session.features?.[feature];
  const canConverse = has("conversations");
  const canIntegrate = has("integrations");
  const canSchedule = has("automations");
  const canReview = session.role === "admin" && session.features?.lab_reviews;
  const base = "projects/" + route(project);
  const get = async (path) => path ? api(path, "GET", undefined, signal).catch(() => null) : null;
  const label = el("h2", { dir: "auto", "data-workspace-project": project }, project);
  const part = () => el("div", {}, waiting());
  const health = part(), work = part(), review = part(), automation = part(), lab = part();
  let pending = false;
  const refresh = button(t("Refresh workspace", "רענון סביבת העבודה"), safe(async () => {
    if (pending) return;
    pending = true;
    refresh.disabled = true;
    grid.setAttribute("aria-busy", "true");
    try {
      const selectedProject = get(canConverse && "projects").then((items) => {
        if (!items) return { record: null, known: null };
        const record = items.find((item) => item.id === project);
        return { record, known: Boolean(record) || items.length >= 100 };
      });
      const scoped = (path) => selectedProject.then(({ known }) => known ? get(base + path) : null);
      const healthData = Promise.all([get("readiness"), get("metrics")]);
      const conversationsData = canConverse && selectedProject.then(({ known }) => {
        if (known === false) return [];
        return known ? get(base + "/conversations?limit=4") : null;
      });
      const workData = Promise.all([get(base + "/history?limit=4"), conversationsData]);
      const fileData = get(canWrite && "approvals?project=" + route(project));
      const integrationData = canIntegrate && scoped("/integrations");
      const scheduleData = canSchedule && scoped("/automations");
      const labData = get(canReview && "lab/reviews");
      const [selection, [ready, metrics], [tasks, conversations], files, integrations, scheduled, proposals] = await Promise.all([
        selectedProject, healthData, workData, fileData, integrationData, scheduleData, labData,
      ]);
      if (signal.aborted) return;
      label.textContent = selection.record?.title || project;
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
  const open = (name, en, he) => button(t(en, he), () => choose(name));
  const grid = el("div", { class: "workspace-grid" },
    el("div", { class: "stack" },
      panel(t("Recent project work", "פעילות אחרונה בפרויקט"), work),
      canSchedule ? panel(t("Scheduled work", "עבודה מתוזמנת"), automation) : null),
    el("div", { class: "stack" },
      panel(t("Runtime health", "זמינות המערכת"), health),
      canWrite ? panel(t("Approval inbox", "תיבת אישורים"), review) : null,
      canReview ? panel(t("Improvement reviews", "בדיקת הצעות שיפור"), lab) : null));
  const intro = el("section", { class: "panel workspace-intro" },
    el("div", { class: "workspace-heading" }, label, refresh),
    el("nav", { class: "actions", "aria-label": t("Workspace shortcuts", "קיצורי דרך בסביבת העבודה") },
      canConverse ? open("conversations", "Open conversations", "פתיחת שיחות") : null,
      open("tasks", "Open task desk", "פתיחת שולחן המשימות"),
      canWrite ? open("knowledge", "Open project knowledge", "פתיחת מאגר הידע בפרויקט") : null,
      canIntegrate ? open("research", "Start research", "התחלת מחקר") : null,
      open("operations", "Open runtime controls", "פתיחת בקרות תפעול")));
  view.append(el("div", { class: "workspace-home" }, intro, grid));
  refresh.click();
  return () => lifecycle.abort();
}
