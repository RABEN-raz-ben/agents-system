// Build the shareable prompt from diagnostic fields. Response bodies, form values,
// exception text and full URLs can all contain private workspace content.
import { actions, button, el } from "./dom.js";

const t = (en, he) => document.documentElement.lang === "he" ? he : en;
const routes = new Set(("session agents projects tasks history events conversations messages runs stream " +
  "cancel resume followup export delete files tools approvals integrations research automations " +
  "skills knowledge memory recipes operations readiness metrics lab reviews settings insights engineering approval execute").split(" "));
const publicDetails = new Set([
  "Invalid request fields", "Resource unavailable", "Action denied", "File already exists", "File unavailable",
  "Task queue is full", "Scheduler unavailable", "State database unavailable", "A valid access key is required",
  "Cross-origin request denied", "Request limit reached. Retry in one minute.", "Request is too large",
  "Run execution failed", "Task execution failed", "Failed to fetch", "Maximum call stack size exceeded",
]);
const errorTypes = new Set(["Error", "TypeError", "SyntaxError", "ReferenceError", "RangeError", "NetworkError",
  "TimeoutError", "SecurityError", "QuotaExceededError"]);
const publicCodes = new Set(("model_unavailable budget_exhausted deadline attempt_limit verification_failed invalid_plan denied " +
  "model_error execution_failed broker_unavailable sandbox_unavailable parser_unavailable credential_unavailable " +
  "approval_required capability_denied destination_denied invalidated conflict limit busy disabled queue_full " +
  "research_unavailable research_search_unavailable research_sports_unavailable research_weather_unavailable " +
  "research_no_sources research_provider_unavailable research_provider_http_error research_timeout research_denied research_expired").split(" "));
const reported = new WeakSet();
const failedRuns = new Set();
let interaction;
let sequence = 0;
// Describe the last observed control without reading its label, attributes or input.
for (const eventName of ["submit", "click", "change"]) {
  document.addEventListener(eventName, event => {
    if (event.target.closest?.(".error-report")) return;
    const control = event.target.closest?.("form, button, input, select, summary, a");
    if (!control) return;
    const form = control.closest("form");
    const action = eventName === "submit" && form?.closest(".login") ? "Submit sign-in"
      : eventName === "submit" && form?.matches(".conversation-composer") ? "Send chat message"
      : eventName === "submit" && form?.matches(".workspace-goal") ? "Start workspace goal"
      : eventName + " " + control.localName;
    interaction = {screen:currentScreen(), action, at:Date.now()};
    sequence++;
  }, true);
}
function screenContext() {
  const screen = currentScreen();
  const action = interaction?.screen === screen && Date.now() - interaction.at < 30000 ? interaction.action : null;
  return { screen, action, sequence };
}
const recent = new Map();
let dialog;
let displayTimer;
const entries = new Map();

function dismissReport() {
  clearTimeout(displayTimer);
  dialog?.close();
  dialog?.remove();
  dialog = null;
  entries.clear();
}

export function clearReports() {
  dismissReport();
  recent.clear();
  failedRuns.clear();
  interaction = null;
}

export function requestContext(path, method) {
  const parts = path.split(/[?#]/, 1)[0].split("/").map(part => routes.has(part) ? part : "{id}");
  return { ...screenContext(), request: method + " /api/" + parts.join("/") };
}

function currentScreen() {
  return document.querySelector(".shell")?.dataset.page || "login";
}

function assetName(url) {
  if (typeof url !== "string" || !url.startsWith(location.origin + "/")) return "";
  const path = url.slice(location.origin.length + 1).split(/[?#]/, 1)[0];
  return /^(?:vendor\/)?[a-z][a-z-]*\.(?:js|css|png)$/.test(path) ? path : "";
}

function sourceFrames(error) {
  if (typeof error?.stack !== "string") return [];
  // Keep only local source locations, omitting function arguments and the error message.
  return error.stack.split("\n").slice(1, 16).flatMap(line => {
    const frame = line.trim().match(/(https?:\/\/[^\s()]+)\)?$/);
    if (!frame?.[1].startsWith(location.origin + "/")) return [];
    const file = frame[1].slice(location.origin.length + 1);
    return /^(?:vendor\/)?[a-z][a-z-]*\.js:\d+:\d+$/.test(file) ? [file] : [];
  }).slice(0, 4);
}

function display() {
  const prompt = t("Please diagnose and fix this Relay error. Use these observations to reproduce it:",
    "נא לאבחן ולתקן את התקלה ב־Relay. אלה הפרטים שנצפו ויכולים לעזור בשחזור:");
  const value = includeMessage => [prompt, ...Array.from(entries.values(), entry =>
    [entry.summary, includeMessage && entry.message].filter(Boolean).join("\n"))].join("\n\n");
  if (dialog?.open) {
    dialog.querySelector("input").checked = false;
    dialog.querySelector("label").hidden = !Array.from(entries.values()).some(entry => entry.message);
    dialog.querySelector("textarea").value = value(false);
    dialog.querySelector("[role=status]").textContent = "";
    return;
  }
  const title = el("h2", {id:"error-report-title"}, t("Error report for Codex", "דוח שגיאה לקודקס"));
  const field = el("textarea", {readonly:true, dir:"auto", rows:9, "aria-labelledby":title.id});
  field.value = value(false);
  const include = el("input", {type:"checkbox", onchange:() => {
    field.value = value(include.checked);
    status.textContent = "";
  }});
  const option = el("label", {hidden:!Array.from(entries.values()).some(entry => entry.message)}, include,
    t("Include the original error message (review it for private details)",
      "צירוף הודעת השגיאה המקורית לדוח (כדאי לבדוק אם יש בה פרטים פרטיים)"));
  const status = el("p", {role:"status"});
  const copy = button(t("Copy prompt", "העתקת הפרומפט"), async () => {
    const content = field.value;
    try {
      await navigator.clipboard.writeText(content);
    } catch {
      field.focus();
      field.select();
      try {
        if (!document.execCommand("copy")) throw Error();
      } catch {
        status.textContent = t("The prompt is selected. Copy it manually.", "הפרומפט מסומן. אפשר להעתיק אותו ידנית.");
        return;
      }
    }
    if (content === field.value) status.textContent = t("Copied. Paste the prompt into Codex.", "הועתק. אפשר להדביק את הפרומפט בקודקס.");
  }, "primary");
  const panel = el("dialog", {class:"error-report", "aria-labelledby":title.id}, title, field, option,
    actions(copy, button(t("Close", "סגירה"), dismissReport)), status);
  panel.addEventListener("cancel", event => { event.preventDefault(); dismissReport(); });
  panel.addEventListener("keydown", event => event.stopPropagation());
  document.body.append(panel);
  dialog = panel;
  panel.showModal();
  copy.focus();
}

export function reportError(error, kind, context = {}) {
  if (error?.name === "AbortError") return;
  if (error && typeof error === "object") {
    if (reported.has(error)) return;
    reported.add(error);
  }
  const {screen, action, sequence:attempt} = {...screenContext(), ...context};
  const type = errorTypes.has(error?.name) ? error.name : "";
  const code = publicCodes.has(context.code) ? context.code : "";
  const info = [kind, type, context.status && "HTTP " + context.status, code,
    publicDetails.has(error?.message) && error.message].filter(Boolean).join(" · ");
  const lines = [t("Screen", "מסך") + ": " + screen, action && t("Last action", "פעולה אחרונה") + ": " + action,
    context.request, info, context.source, ...sourceFrames(error)].filter(Boolean);
  const key = lines.join("\n");
  const previous = recent.get(key);
  if (previous?.attempt === attempt && Date.now() - previous.at < 60000) return;
  if (recent.size >= 32) recent.delete(recent.keys().next().value);
  recent.set(key, {at:Date.now(), attempt});
  if (entries.size >= 6) entries.delete(entries.keys().next().value);
  const original = typeof error === "string" ? error : error?.message;
  const sanitized = typeof original === "string" && context.accessKey ? original.replaceAll(context.accessKey, "[redacted]") : original;
  const message = typeof sanitized === "string" && !publicDetails.has(original) && sanitized !== String(context.status)
    ? sanitized.replace(/\bmac\.\d+\.[a-f0-9]{64}\b/gi, "[redacted]")
      .replace(/Bearer\s+[^\s,;]+/gi, "Bearer [redacted]").slice(0, 500) : null;
  const quoted = message && t("Original error message", "הודעת השגיאה המקורית") + ": " + JSON.stringify(message);
  entries.set(key, {summary:new Date().toISOString() + "\n" + key, message:quoted});
  // Let the failing action finish rendering its inline feedback and restore its focus first.
  clearTimeout(displayTimer);
  if (dialog?.open) display();
  else displayTimer = setTimeout(display, 0);
}

export function reportFailedRun(kind, run, path) {
  if (run.status !== "failed") return;
  const key = kind + "/" + run.id;
  if (failedRuns.has(key)) return;
  if (failedRuns.size >= 128) failedRuns.delete(failedRuns.values().next().value);
  failedRuns.add(key);
  const error = typeof run.error === "string" ? {message:run.error} : run.error;
  reportError(error, kind, {...requestContext(path, "GET"), code:error?.code});
}

window.addEventListener("error", event => {
  if (event instanceof ErrorEvent) {
    const file = assetName(event.filename);
    reportError(event.error ?? event.message, "JavaScript", {source:file && [file, event.lineno, event.colno].join(":")});
  } else if (event.target?.matches?.("script, link[rel=stylesheet], img")) {
    reportError(null, "Resource load · " + event.target.tagName.toLowerCase(),
      {source:assetName(event.target.src || event.target.href)});
  }
}, true);
window.addEventListener("unhandledrejection", event => reportError(event.reason, "Unhandled promise rejection"));
