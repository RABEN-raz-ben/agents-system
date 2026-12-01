import { actions, button, el, field, panel } from "./dom.js";
import { safe, t } from "./app.js";
import { approvalCard, researchResult } from "./integration-approvals.js";
import { guarded, missingProject, muted, projectIntegrations, submit } from "./integration-view.js";
import { toolAction, toolOptions } from "./tool-panels.js";

export function researchPage(view, { project, session, openConversations }) {
  if (session.role === "viewer") {
    view.append(muted("Research requires an operator or administrator key.", "למחקר נדרש מפתח מפעיל או מנהל."));
    return;
  }
  const { request, dispose, signal } = projectIntegrations(project);
  const isAdmin = session.role === "admin";
  const compose = el("div", {});
  const history = el("div", { "aria-live": "polite" });
  const start = toolAction(t("Start research", "התחלת מחקר"), compose);
  const provider = el("select", { required: true });
  const query = el("textarea", { minlength: 5, maxlength: 1200, required: true, dir: "auto" });
  const urls = el("textarea", { maxlength: 4000, dir: "ltr", spellcheck: "false" });
  const limit = el("select", {}, [1, 2, 3, 4].map((n) => el("option", { value: n }, n)));
  limit.value = "3";
  const refresh = button(t("Refresh reports", "רענון דוחות"), null);
  const review = submit("Request research", "בקשת מחקר");

  async function decide(id, approve) {
    try {
      await request("/approvals/" + encodeURIComponent(id) + "/decision", "POST", { approve });
    } finally {
      if (!signal.aborted) await load(id);
    }
  }
  async function ask() {
    const sources = urls.value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
    if (sources.length > 4) throw Error(t("Use up to four source URLs.", "אפשר להזין עד ארבע כתובות מקור."));
    for (const raw of sources) {
      try {
        const url = new URL(raw);
        if (raw.length > 512 || url.protocol !== "https:" || url.username || url.password) throw Error();
      } catch {
        throw Error(t("Each source needs an HTTPS URL.", "כל מקור דורש כתובת HTTPS."));
      }
    }
    const receipt = await request("/research", "POST", {
      integration: provider.value, query: query.value.trim(), sources, limit: Number(limit.value),
    });
    if (signal.aborted) return;
    query.value = "";
    urls.value = "";
    await load(receipt.id);
    if (!signal.aborted) {
      start.open = false;
      history.querySelector(`[data-approval="${CSS.escape(receipt.id)}"] > summary`)?.focus();
    }
  }
  const form = el("form", { class: "form", onsubmit: guarded(review, ask) },
    field(t("Research question", "שאלת המחקר"), query),
    toolOptions(t("Source settings", "הגדרות מקורות"),
      field(t("Web integration", "אינטגרציית אינטרנט"), provider),
      field(t("Source URLs, one per line (optional)", "כתובות מקור, אחת בכל שורה (לא חובה)"), urls),
      field(t("Maximum cited sources", "מספר מקורות מרבי לציטוט"), limit)),
    muted("An administrator reviews the query and destinations before Relay fetches sources.",
      "מנהל בודק את השאילתה והיעדים לפני ש־Relay אוסף מקורות."),
    actions(review),
  );

  async function load(current) {
    const data = await request();
    if (signal.aborted) return;
    const entries = data.integrations.filter((item) => item.enabled && item.kind === "web");
    const selection = provider.value;
    provider.replaceChildren(...entries.map((item) => el("option", { value: item.id }, item.id)));
    if (entries.some((item) => item.id === selection)) provider.value = selection;
    compose.replaceChildren(entries.length ? form : muted(
      "Enable a web integration for this project to begin research.",
      "להתחלת מחקר יש להפעיל אינטגרציית אינטרנט בפרויקט.",
    ));
    const reports = data.approvals.filter((item) => item.capability === "research.run");
    const opened = new Set([...history.querySelectorAll("details[open]")].map((entry) => entry.dataset.approval));
    if (current) opened.add(current);
    history.replaceChildren(...reports.map((item) => approvalCard(
      item, isAdmin, decide, researchResult, opened.has(item.id) || item.status === "pending",
    )));
    if (!reports.length) history.append(entries.length
      ? muted("Choose “Start research” to submit your first question.", "כדי לשלוח שאלה ראשונה, בחרו ב״התחלת מחקר״.")
      : muted("Research requires an enabled web integration for this project.", "כדי להתחיל מחקר נדרש חיבור אינטרנט פעיל במסך האינטגרציות של הפרויקט."));
  }
  refresh.onclick = guarded(refresh, () => load());
  compose.append(muted("Loading research…", "המחקר נטען…"));
  view.append(el("div", { class: "stack" },
    panel(t("Reports and approvals", "דוחות ואישורים"), start, history, actions(refresh)),
  ));
  void safe(async () => {
    try {
      await load();
    } catch (error) {
      if (error.status !== 404) {
        if (!signal.aborted) compose.replaceChildren(muted("Could not load research.", "לא ניתן לטעון את המחקר."));
        throw error;
      }
      if (!signal.aborted) {
        start.open = true;
        compose.replaceChildren(missingProject(openConversations));
      }
    }
  })();
  return dispose;
}
