import { plannedTeam } from "./strength.js";
import { api, t } from "./app.js";
import { el } from "./dom.js";
import { approvalCard } from "./integration-approvals.js";
import { decisionLabel } from "./integration-view.js";

export function updateWebReview(panel, run, project, isAdmin, signal) {
  const approval = run.plan?.approval;
  const pending = run.status === "running" && approval?.capability === "research.run" && approval.status === "pending";
  panel.hidden = !pending;
  if (!pending) {
    if (panel.childElementCount) panel.replaceChildren();
    delete panel.dataset.approvalId;
    return;
  }
  if (panel.dataset.approvalId === approval.id) return;
  panel.dataset.approvalId = approval.id;
  const decide = (id, approve) => api(
    "projects/" + encodeURIComponent(project) + "/integrations/approvals/" + encodeURIComponent(id) + "/decision",
    "POST", {approve}, signal);
  panel.replaceChildren(el("h3", {}, t("Check online sources", "בדיקת מקורות באינטרנט")),
    approvalCard(approval, isAdmin, decide, undefined, true));
}

export function webActivity(detail) {
  const labels = {
    search: t("Searching", "מחפש ב־"),
    fetch: t("Reading", "קורא מתוך"),
    synthesize: t("Preparing the answer", "מכין תשובה מהמקורות"),
  };
  return el("span", {class: "chat-web-activity", "data-stage": detail.stage},
    el("span", {}, labels[detail.stage]),
    detail.host ? el("bdi", {class: "chat-web-host", dir: "ltr", title: detail.host}, detail.host) : null);
}

export function researchPlan(run, caps) {
  if (run.strategy !== "research") return null;
  const approval = run.plan?.approval;
  return el("div", {class: "plan-content"},
    el("p", {class: "plan-mode"}, t("Web research", "מחקר באינטרנט")),
    plannedTeam(t, run, caps),
    approval ? el("p", {class: "muted"}, el("bdi", {}, approval.integration), " · ", decisionLabel(approval.status)) : null);
}

export function chatError(error) {
  const labels = {
    research_unavailable: t("Enable a matching Web integration in this project’s Integrations to check the sources.",
      "כדי לבדוק את המקורות, יש להפעיל חיבור אינטרנט מתאים במסך האינטגרציות של הפרויקט."),
    research_search_unavailable: t("DuckDuckGo did not return results. You can send a public source link or choose another search provider in Integrations.",
      "DuckDuckGo לא החזיר תוצאות. אפשר לשלוח קישור למקור ציבורי לבדיקה או לבחור ספק חיפוש אחר בהגדרות האינטגרציות."),
    research_weather_unavailable: t("Open-Meteo could not find a forecast for this city.",
      "לא נמצאה תחזית ב־Open-Meteo לעיר שצוינה."),
    research_denied: t("The administrator declined the web check.", "המנהל דחה את הבקשה לבדיקה באינטרנט."),
    research_expired: t("The web check approval expired. Send the question again to request approval.",
      "פג תוקף הבקשה לבדיקה באינטרנט. אפשר לשלוח שוב את השאלה כדי לבקש אישור."),
  };
  return labels[error?.code] ?? error?.message ?? "";
}
