import { reportFailedRun } from "./error-report.js";
import { actions, button, el, facts, panel } from "./dom.js";
import { api, notify, safe, t } from "./app.js";
import { toolAction } from "./tool-panels.js";
import {
  automationAction, automationBusy, automationComposer, automationJson, reuseWorkflow, scheduleDate, triggerSummary,
} from "./automation-compose.js";

const POLL_MS = 3200;
const STATUS = {
  active: ["Active", "פעיל"],
  enabled: ["Active", "פעיל"],
  paused: ["Paused", "מושהה"],
  scheduled: ["Scheduled", "מתוזמן"],
  queued: ["Queued", "בתור"],
  running: ["Running", "בהרצה"],
  retrying: ["Retrying", "בניסיון חוזר"],
  completed: ["Completed", "הושלם"],
  failed: ["Failed", "נכשל"],
  cancelled: ["Cancelled", "בוטל"],
  interrupted: ["Interrupted", "נקטע"],
  uncertain: ["Outcome uncertain", "התוצאה אינה ודאית"],
  expired: ["Expired", "פג תוקף"],
  skipped: ["Skipped", "דולג"],
  pending: ["Pending", "ממתין"],
  review: ["Needs review", "נדרשת בדיקה"],
};
const NOTICE_HE = {
  completed: "התהליך הושלם. פרטי ההרצה כוללים אסמכתאות לכל שלב.",
  failed: "התהליך נכשל. ניתן לבדוק את השלב שנכשל ואת הניסיונות שתועדו.",
  cancelled: "התהליך בוטל. מומלץ לבדוק אילו שלבים הושלמו לפני הפעלה מחדש.",
  expired: "התהליך הגיע למגבלת זמן או שתוקף התזמון פג.",
  skipped: "ההפעלה דולגה. אפשר לבדוק את הסיבה בפרטי ההרצה.",
  uncertain: "ייתכן שהפעולה כבר בוצעה. יש לבדוק את היעד לפני ניסיון נוסף.",
};
const SOURCES = {
  scheduled: ["Schedule", "תזמון"],
  manual: ["Manual run", "הפעלה ידנית"],
  event: ["Event", "אירוע"],
};

const label = (status) => STATUS[status] ? t(...STATUS[status]) : status || "—";
const state = (status) => el("span", { class: "badge " + (status || "") }, label(status));
const muted = (message) => el("p", { class: "muted" }, message);
const route = (value) => "/" + encodeURIComponent(value);
const detail = (summary, content) => el("details", {}, el("summary", {}, summary), content);

function command(title, run, style) {
  const control = button(title, null, style);
  control.onclick = automationBusy(control, run);
  return control;
}

function confirmControl(labels, prose, run, style = "danger") {
  const open = button(labels[0], null, style);
  const yes = command(labels[1], async () => {
    await run();
    review.hidden = true;
    open.setAttribute("aria-expanded", "false");
    open.focus();
  }, style);
  const no = button(t("Keep current setting", "שמירת ההגדרה הנוכחית"), () => {
    review.hidden = true;
    open.setAttribute("aria-expanded", "false");
    open.focus();
  });
  const review = el("div", { class: "schedule-confirm", hidden: true },
    muted(prose), actions(no, yes));
  open.setAttribute("aria-expanded", "false");
  open.onclick = () => {
    review.hidden = false;
    open.setAttribute("aria-expanded", "true");
    no.focus();
  };
  return el("div", { class: "schedule-control" }, open, review);
}

function renderStep(checkpoint, openIntegrations) {
  const result = checkpoint.result;
  const needsReview = result?.approval_id;
  return el("li", { class: "schedule-checkpoint" },
    el("div", { class: "schedule-row" },
      el("bdi", { class: "code break" }, checkpoint.id),
      state(checkpoint.status),
      checkpoint.attempts != null ? el("span", { class: "muted" },
        t("Attempts", "ניסיונות") + " · " + checkpoint.attempts) : null),
    checkpoint.error ? automationJson(checkpoint.error) : null,
    result != null ? detail(t("Execution receipt", "אסמכתת ביצוע"), automationJson(result)) : null,
    needsReview && openIntegrations ? button(t("Open integration approvals", "פתיחת אישורי אינטגרציה"), openIntegrations) : null,
  );
}

export function automationsPage(view, { project, session, openIntegrations }) {
  if (session.role === "viewer") {
    view.append(panel(t("Workflow access", "גישה לתהליכי עבודה"),
      muted(t("An operator key is required.", "נדרש מפתח מפעיל."))));
    return () => {};
  }

  const admin = session.role === "admin";
  const base = "projects/" + encodeURIComponent(project) + "/automations";
  const page = new AbortController();
  const active = () => !page.signal.aborted && view.isConnected;
  const call = (path = "", method = "GET", body, signal = page.signal) => api(base + path, method, body, signal, {allowMissing:!path && method === "GET"});
  const loadError = el("div", { role: "status", class: "schedule-load-error" });
  const controls = el("div", { class: "schedule-top" });
  const composer = el("div", {});
  const schedules = el("div", { class: "schedule-list" });
  const notices = el("div", { class: "schedule-list" });
  const runs = el("div", { class: "schedule-list" });
  const runDetail = el("div", { class: "stack", "aria-live": "polite" });
  const signing = el("div", {});
  const manualKeys = new Map();
  let current, selected, timer, refreshing, itemStamp, runStamp, noticeStamp, switchStamp, runRequest, detailsStamp;
  const refreshButton = command(t("Refresh dashboard", "רענון לוח הבקרה"), () => refresh(true));
  const lookupTitle = (scheduleId) => current?.items.find((item) => item.id === scheduleId)?.title || scheduleId;
  const filter = el("select", { "aria-label": t("Filter run status", "סינון לפי מצב הרצה") },
    el("option", { value: "" }, t("All runs", "כל ההרצות")),
    ["queued", "running", "completed", "failed", "cancelled", "uncertain", "expired"].map((status) =>
      el("option", { value: status }, label(status))));
  filter.onchange = () => renderRuns();

  view.append(
    controls,
    loadError,
    el("div", { class: "schedule-dashboard" },
      el("div", { class: "stack" },
        panel(t("Project workflows", "תהליכים בפרויקט"), composer, schedules), signing),
      el("div", { class: "stack" },
        panel(t("Run history", "היסטוריית הרצות"), actions(filter, refreshButton), runs), runDetail,
        panel(t("Notifications", "התראות"), notices))),
  );
  loadError.textContent = t("Loading scheduled workflows…", "התהליכים המתוזמנים נטענים…");

  function renderSwitch(enabled, hostDisabled) {
    const value = JSON.stringify([enabled, hostDisabled]);
    if (switchStamp === value) return;
    switchStamp = value;
    const badge = state(enabled ? "active" : "paused");
    const title = el("h2", {}, t("Background scheduler", "מתזמן ברקע"));
    const toggle = admin && !hostDisabled ? confirmControl(
      enabled ? [t("Pause all automation", "השהיית כל האוטומציות"), t("Confirm global pause", "אישור השהיה כללית")]
        : [t("Enable scheduling", "הפעלת התזמון"), t("Confirm global enable", "אישור הפעלה כללית")],
      enabled ? t("Pause background work in every project and stop active runs?",
        "להשהות את העבודה ברקע בכל הפרויקטים ולעצור הרצות פעילות?")
        : t("Enable approved workflows in every project?", "להפעיל תהליכים מאושרים בכל הפרויקטים?"),
      async () => {
        await api("automations/kill-switch", "POST", { enabled: !enabled }, page.signal);
        if (active()) await refresh(true);
      },
      enabled ? "danger" : "primary",
    ) : null;
    controls.replaceChildren(el("section", { class: "panel schedule-switch" },
      el("div", { class: "schedule-row" }, title, badge),
      hostDisabled ? muted(t("The host has disabled automation execution.", "השרת השבית הרצות אוטומטיות.")) : null,
      toggle,
    ));
  }

  function keyPanel(value) {
    signing.replaceChildren(panel(t("Webhook signing key", "מפתח חתימת וובהוק"),
      muted(t("Copy the key now. Relay will show it only when it is issued.",
        "יש להעתיק את המפתח עכשיו. Relay יציג אותו רק במועד ההנפקה.")),
      el("dl", { class: "facts" },
        el("dt", {}, t("Webhook path", "נתיב הוובהוק")),
        el("dd", { dir: "ltr", class: "break code" }, value.path),
        el("dt", {}, t("Signing version", "גרסת חתימה")),
        el("dd", {}, value.signing_version),
        el("dt", {}, t("Signing key", "מפתח חתימה")),
        el("dd", { dir: "ltr", class: "break code" }, value.key)),
      actions(button(t("Hide key", "הסתרת מפתח"), () => signing.replaceChildren()))));
    signing.scrollIntoView({ block: "nearest" });
  }

  function makeSchedule(item) {
    const specification = item.spec;
    const currentState = item.status;
    const disabled = currentState !== "enabled";
    const wrapper = el("details", { class: "note schedule-item", "data-schedule-id": item.id },
      el("summary", {}, el("span", { dir: "auto" }, item.title), state(currentState)),
      facts([
        [t("Trigger", "גורם הפעלה"), triggerSummary(specification?.trigger)],
        [t("Next run", "ההרצה הבאה"), scheduleDate(item.next_due)],
        [t("Expires", "פג תוקף"), scheduleDate(specification?.expires_at)],
        [t("Latest run", "ההרצה האחרונה"), label(item.latest_run_status)],
      ]),
      ...(specification?.steps?.length ? [el("ol", { class: "schedule-plan" },
        specification.steps.map((step) => el("li", {}, automationAction(step.action, current.actions))))] : []),
      specification ? detail(t("Reviewed definition", "הגדרה שנבדקה"), automationJson(specification)) : null);
    if (["enabled", "paused"].includes(currentState)) {
      const toggle = admin || !disabled ? command(
        disabled ? t("Resume workflow", "המשך התהליך") : t("Pause workflow", "השהיית התהליך"),
        async () => {
          await call(route(item.id) + "/state", "POST", { enabled: disabled });
          if (active()) await refresh(true);
        }, disabled ? "primary" : "") : null;
      const runNow = disabled ? null : command(t("Run now", "הפעלה מיידית"), async () => {
        const key = manualKeys.get(item.id) || (crypto.randomUUID?.() ?? Date.now() + "-" + Math.random().toString(16).slice(2));
        manualKeys.set(item.id, key);
        const result = await call(route(item.id) + "/run", "POST", { idempotency_key: key });
        manualKeys.delete(item.id);
        if (!active()) return;
        if (result?.id || result?.run?.id) selected = result?.id || result.run.id;
        await refresh(true);
      });
      if (runNow && !current.enabled) runNow.disabled = true;
      wrapper.append(actions(toggle, runNow));
    }
    if (admin && specification?.trigger?.kind === "event") {
      wrapper.append(confirmControl(
        [t("Issue webhook key", "הנפקת מפתח וובהוק"), t("Confirm webhook key issue", "אישור הנפקת מפתח")],
        t("Issuing a key invalidates the previous key for this workflow.",
          "הנפקת מפתח מבטלת את המפתח הקודם של התהליך."),
        async () => {
          const key = await call(route(item.id) + "/webhook-key", "POST", {});
          if (active()) keyPanel(key);
        }, ""));
    }
    return wrapper;
  }

  function renderSchedules() {
    const value = JSON.stringify([current.enabled, current.items]);
    if (value === itemStamp) return;
    itemStamp = value;
    const open = new Set([...schedules.querySelectorAll("details[data-schedule-id][open]")]
      .map((node) => node.dataset.scheduleId));
    const cards = current.items.map((item) => {
      const card = makeSchedule(item);
      card.open = open.has(item.id);
      return card;
    });
    schedules.replaceChildren(...cards);
    if (!cards.length) schedules.append(muted(t("No scheduled workflows in this project.", "אין תהליכים מתוזמנים בפרויקט הזה.")));
  }

  function renderRuns() {
    const filtered = current?.runs.filter((run) => !filter.value || run.status === filter.value) || [];
    const value = JSON.stringify([filter.value, selected, filtered.map((run) => [run.id, run.status, run.scheduled_for])]);
    if (value === runStamp) return;
    runStamp = value;
    runs.replaceChildren(...filtered.map((run) => el("button", {
      type: "button", class: "schedule-run", "aria-pressed": run.id === selected ? "true" : "false",
      onclick: safe(async () => {
        selected = run.id;
        detailsStamp = null;
        renderRuns();
        await openRun(run.id);
      }),
    },
    el("span", { class: "schedule-row" }, el("strong", { dir: "auto" }, lookupTitle(run.schedule_id)), state(run.status)),
    el("span", { class: "muted", dir: "auto" }, scheduleDate(run.scheduled_for)),
    )));
    if (!filtered.length) runs.append(muted(t("No matching runs.", "אין הרצות תואמות.")));
  }

  function renderNotifications() {
    const value = JSON.stringify(current.notifications);
    if (value === noticeStamp) return;
    noticeStamp = value;
    notices.replaceChildren(...current.notifications.map((message) => el("article", {
      class: "schedule-notification" + (message.read_at ? "" : " unread"),
    },
    el("strong", { dir: "auto" }, lookupTitle(message.schedule_id)),
    el("p", { dir: "auto" }, t(message.message, NOTICE_HE[message.kind] || message.message)),
    el("p", { class: "muted" }, scheduleDate(message.created_at)),
    actions(
      message.run_id ? button(t("Inspect run", "בדיקת ההרצה"), safe(async () => {
        selected = message.run_id;
        detailsStamp = null;
        renderRuns();
        await openRun(message.run_id);
      })) : null,
      !message.read_at ? command(t("Mark read", "סימון כנקראה"), async () => {
        await call("/notifications" + route(message.id) + "/ack", "POST", {});
        if (active()) await refresh(true);
      }) : null),
    )));
    if (!current.notifications.length) notices.append(muted(t("No notifications.", "אין התראות.")));
  }

  async function openRun(id) {
    runRequest?.abort();
    runRequest = new AbortController();
    const signal = AbortSignal.any([page.signal, runRequest.signal]);
    const run = await call("/runs" + route(id), "GET", undefined, signal);
    if (!active() || signal.aborted || selected !== id) return;
    reportFailedRun("Scheduled workflow failed", run, base + "/runs" + route(id));
    const value = JSON.stringify(run);
    if (value === detailsStamp) return;
    detailsStamp = value;
    const close = button(t("Close run details", "סגירת פרטי ההרצה"), () => {
      selected = null;
      detailsStamp = null;
      renderRuns();
      runDetail.replaceChildren();
    });
    const cancel = ["queued", "running", "retrying"].includes(run.status)
      ? command(t("Cancel run", "ביטול ההרצה"), async () => {
        await call("/runs" + route(run.id) + "/cancel", "POST", {});
        if (active()) await refresh(true);
      }, "danger") : null;
    const card = panel(t("Run details", "פרטי הרצה"),
      el("div", { class: "schedule-row" }, el("h3", { dir: "auto" }, lookupTitle(run.schedule_id)), state(run.status)),
      facts([
        [t("Run ID", "מזהה הרצה"), run.id],
        [t("Scheduled for", "מועד מתוזמן"), scheduleDate(run.scheduled_for)],
        [t("Started", "התחלה"), scheduleDate(run.started_at)],
        [t("Finished", "סיום"), scheduleDate(run.finished_at || (!["queued", "running"].includes(run.status) ? run.updated_at : null))],
        [t("Trigger source", "מקור ההפעלה"), SOURCES[run.source] ? t(...SOURCES[run.source]) : run.source],
      ]),
      run.error ? automationJson(run.error) : null,
      run.event ? detail(t("Event context", "הקשר האירוע"), automationJson(run.event)) : null,
      el("ol", { class: "schedule-plan" }, (run.steps || []).map((step) => renderStep(step, openIntegrations))),
      admin && session.features?.skills && run.status === "completed" && run.steps?.length &&
        run.steps.every(step=>step.status === "completed" && !step.result?.approval_id) ? reuseWorkflow({
          run, request:call, catalog:current.actions, templates:current.templates,
          active:()=>active() && selected===run.id, refresh:()=>refresh(true),
        }) : null,
      actions(close, cancel),
    );
    runDetail.replaceChildren(card);
  }

  async function refresh(manual = false) {
    if (refreshing) return refreshing;
    refreshing = (async () => {
      try {
        const data = await call();
        if (!active()) return;
        current = data;
        loadError.textContent = "";
        if (!composer.hasChildNodes()) composer.append(toolAction(t("New workflow", "תהליך חדש"),
          automationComposer({
            admin, request: call, catalog: current.actions, templates: current.templates,
            active, refresh: () => refresh(true),
          })));
        renderSwitch(current.enabled, current.environment_disabled);
        renderSchedules();
        renderRuns();
        renderNotifications();
        if (selected) await openRun(selected);
      } catch (error) {
        if (error.name === "AbortError" || !active()) return;
        loadError.textContent = error.status === 404
          ? t("Select an existing project in the project field.", "יש לבחור פרויקט קיים בשדה הפרויקט.")
          : t("The schedule dashboard could not refresh.", "לא ניתן לרענן את לוח התזמון.");
        if (manual) notify(error.message);
      } finally {
        refreshing = null;
        if (active()) {
          clearTimeout(timer);
          timer = setTimeout(refresh, POLL_MS);
        }
      }
    })();
    return refreshing;
  }

  refresh();
  return () => {
    clearTimeout(timer);
    page.abort();
    runRequest?.abort();
  };
}
