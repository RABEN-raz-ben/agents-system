import { actions, brokerLink, button, el, facts } from "./dom.js";
import { api, t } from "./app.js";
import { citedLink, decisionLabel, effectLabel, guarded, jsonView } from "./integration-view.js";

export function approvalCard(record, isAdmin, decide, renderResult = jsonView, opened = false) {
  const id = record.id;
  const destinations = Array.isArray(record.destinations) ? record.destinations.join(", ") : record.destinations;
  const expires = Date.parse(record.expires_at);
  const expiry = Number.isFinite(expires) ? new Intl.DateTimeFormat(document.documentElement.lang,
    { dateStyle: "medium", timeStyle: "medium" }).format(expires) : "—";
  const status = record.status === "pending" && expires <= Date.now() ? "expired" : record.status;
  const approve = button(t("Approve and run", "אישור והפעלה"), null, "primary");
  const reject = button(t("Reject action", "דחיית הפעולה"), null);
  const branchRace = record.capability === "pull.create_pinned";
  const consent = el("input", { type: "checkbox" });
  if (branchRace) {
    approve.disabled = true;
    consent.onchange = () => { approve.disabled = !consent.checked; };
  }
  for (const [control, allowed] of [[approve, true], [reject, false]]) {
    control.onclick = guarded(control, async () => {
      const peer = allowed ? reject : approve;
      peer.disabled = true;
      consent.disabled = true;
      try {
        await decide(id, allowed, branchRace && allowed && consent.checked);
      } finally {
        consent.disabled = false;
        peer.disabled = !allowed && branchRace && !consent.checked;
      }
    });
  }
  let review = null;
  if (record.capability === "delivery.publish" && status === "pending") {
    const diff = el("pre", { class: "report code", dir: "ltr" });
    const show = button(t("Review adopted diff", "הצגת השינוי שאומץ"), null);
    show.onclick = guarded(show, async () => {
      const { candidate_id, base_revision, candidate_revision } = record.arguments;
      const result = await api("projects/" + encodeURIComponent(record.project) + "/engineering/actions", "POST", {
        operation: "repository.review", arguments: { candidate_id, base_revision, candidate_revision },
      });
      diff.textContent = result.diff;
    });
    review = el("div", { class: "integration-request" }, show, diff);
  }
  const error = record.error?.message || record.error?.code || record.error;
  return el("details", { class: "note integration-approval", open: opened, "data-approval": id },
    el("summary", { class: "break" },
      el("bdi", {}, record.capability), " · ", decisionLabel(status)),
    record.summary ? el("p", { class: "integration-request break", dir: "auto" }, record.summary) : null,
    facts([
      [t("Effect", "השפעה"), effectLabel(record.effect)],
      [t("Destinations", "יעדים"), destinations || "—"],
      [t("Approval expires", "תוקף האישור"), expiry],
      [t("Integration", "אינטגרציה"), record.integration],
      [t("Integration revision", "גרסת האינטגרציה"), record.revision],
    ]),
    el("div", { class: "integration-request" },
      el("strong", {}, t("Exact request arguments", "ארגומנטים מדויקים לבקשה")),
      jsonView(record.arguments)),
    branchRace ? el("p", { class: "integration-request" }, t(
      "GitHub creates a draft from branch names. The tips may move during submission. A draft may already exist on different commits if confirmation fails. Check GitHub manually before any further action.",
      "GitHub יוצר טיוטה לפי שמות הענפים. ראשי הענפים עשויים להשתנות במהלך השליחה. אם האימות נכשל, ייתכן שכבר קיימת טיוטה לגרסאות אחרות. יש לבדוק זאת ב־GitHub לפני פעולה נוספת.")) : null,
    review,
    isAdmin && status === "pending" && branchRace ? el("label", { class: "row" }, consent,
      t("I authorize one branch-based draft with this risk.", "אני מאשר שליחת טיוטה אחת לפי הענפים עם סיכון זה.")) : null,
    isAdmin && status === "pending" ? actions(approve, reject) : null,
    status === "pending" && !isAdmin
      ? el("p", { class: "muted" }, t("An administrator must review this request.", "נדרשת בדיקה של מנהל."))
      : null,
    error ? el("p", { class: "run-error", dir: "auto" },
      typeof error === "string" ? error : JSON.stringify(error)) : null,
    record.result == null ? null : renderResult(record.result),
  );
}

export function researchResult(result) {
  const sources = Array.isArray(result.sources) ? result.sources : [];
  return el("section", { class: "integration-result" },
    el("h3", { dir: "auto" }, result.title || t("Cited report", "דוח עם מקורות")),
    result.note_id ? el("p", { class: "muted" },
      t("Saved to the project library", "נשמר בספריית הפרויקט"), " · ",
      el("bdi", { class: "code break" }, result.note_id)) : null,
    facts([
      [t("Synthesis", "שיטת ניסוח"), result.method === "local_model"
        ? t("Local model with source quotes", "מודל מקומי עם ציטוטים מהמקורות")
        : t("Extracted source evidence", "מיצוי ראיות מהמקורות")],
      [t("Source hosts", "אתרי מקור"), result.independent_hosts],
      [t("Unavailable sources", "מקורות שלא אוחזרו"), result.unavailable],
    ]),
    el("pre", { class: "report integration-report", dir: "auto" }, result.report),
    sources.length ? el("div", {},
      el("h4", {}, t("Sources", "מקורות")),
      el("ol", { class: "integration-sources" },
        sources.map((source) => el("li", { class: "break" },
          source.id ? el("bdi", { class: "code" }, `[${source.id}]`, " ") : null,
          citedLink(source.url, source.title || source.url),
          source.excerpt ? el("p", { dir: "auto" }, source.excerpt) : null,
          source.sha256 ? el("small", { class: "muted code break", dir: "ltr" }, "SHA-256 ", source.sha256) : null)),
      )) : null,
  );
}

export function browserResult(result) {
  const link = brokerLink(result.screenshot?.screenshot_url, "s", t("Open browser screenshot", "פתיחת צילום המסך מהדפדפן"));
  return el("section", { class: "integration-result" },
    el("h3", {}, t("Isolated browser observation", "תצפית דפדפן מבודדת")),
    link ? el("div", { class: "row" }, link) : null,
    jsonView(result),
  );
}
