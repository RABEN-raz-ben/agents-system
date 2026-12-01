import { api, safe, t } from "./app.js";
import { button, el } from "./dom.js";

export function projectIntegrations(project) {
  const controller = new AbortController();
  const base = "projects/" + encodeURIComponent(project) + "/integrations";
  return {
    signal: controller.signal,
    request: (path = "", method = "GET", data) => api(base + path, method, data, controller.signal, {allowMissing:!path && method === "GET"}),
    dispose: () => controller.abort(),
  };
}

export const submit = (en, he) => el("button", { class: "primary", type: "submit" }, t(en, he));
export const muted = (en, he) => el("p", { class: "muted" }, t(en, he));

export function missingProject(openConversations) {
  return el("div", {}, muted("Select a saved project or create one in Conversations.",
    "יש לבחור פרויקט שמור או ליצור פרויקט חדש באזור השיחות."),
  openConversations ? button(t("Open Conversations", "פתיחת אזור השיחות"), openConversations) : null);
}

export function guarded(control, action) {
  return safe(async () => {
    if (control.disabled) return;
    control.disabled = true;
    try {
      await action();
    } finally {
      control.disabled = false;
    }
  });
}

export function jsonInput(label, maximum = 20000) {
  return el("textarea", { maxlength: maximum, dir: "ltr", spellcheck: "false", "aria-label": label });
}

export function objectValue(input) {
  let data;
  try {
    data = JSON.parse(input.value || "{}");
  } catch {
    throw Error(t("Enter valid JSON.", "יש להזין JSON תקין."));
  }
  if (data === null || typeof data !== "object" || Array.isArray(data))
    throw Error(t("Enter a JSON object.", "יש להזין אובייקט JSON."));
  return data;
}

export function jsonView(data) {
  return el("pre", { class: "report code integration-json", dir: "ltr" },
    JSON.stringify(data, null, 2));
}

export function citedLink(raw, text) {
  try {
    const url = new URL(raw);
    if (url.protocol !== "https:" || url.username || url.password) return text;
    return el("a", { href: url.href, rel: "noopener noreferrer", target: "_blank", dir: "auto" }, text);
  } catch {
    return text;
  }
}

export function decisionLabel(status) {
  return ({
    pending: t("Pending", "ממתין לאישור"),
    approved: t("Approved", "אושר"),
    running: t("Running", "בביצוע"),
    executing: t("Executing", "בביצוע"),
    completed: t("Completed", "הושלם"),
    executed: t("Executed", "בוצע"),
    rejected: t("Rejected", "נדחה"),
    denied: t("Denied", "נדחה"),
    expired: t("Expired", "תוקף האישור פג"),
    failed: t("Failed", "נכשל"),
    interrupted: t("Interrupted", "נקטע"),
    uncertain: t("Outcome unconfirmed", "התוצאה אינה ודאית"),
    invalidated: t("Invalidated", "בוטל בעקבות שינוי"),
  })[status] || status;
}

export function effectLabel(effect) {
  return ({
    read: t("Read only", "קריאה בלבד"),
    read_only: t("Read only", "קריאה בלבד"),
    reversible_write: t("Reversible write", "שינוי הפיך"),
    external_communication: t("External communication", "תקשורת עם גורם חיצוני"),
    destructive: t("Destructive action", "פעולה הרסנית"),
    production: t("Production change", "שינוי בסביבת הייצור"),
    production_change: t("Production change", "שינוי בסביבת הייצור"),
  })[effect] || effect;
}
