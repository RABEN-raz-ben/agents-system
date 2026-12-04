import { actions, button, el, facts, field } from "./dom.js";
import { safe, t } from "./app.js";
import { engineeringRequest } from "./engineering.js";

const reviewState = (status) => ({
  verified: t("Verified", "אומת"), adopted: t("Adopted", "השינויים הוחלו"), rolled_back: t("Rolled back", "הגרסה שוחזרה"),
})[status] ?? status;
const stageName = (stage) => ({
  inspect: t("Inspecting the repository", "סקירת המאגר"), plan: t("Planning", "תכנון"),
  act: t("Selecting an action", "בחירת פעולה"), execute: t("Applying an action", "ביצוע פעולה"),
  verify: t("Checking the candidate", "בדיקת ההצעה"), review: t("Reviewing the change", "סקירת השינויים"),
  complete: t("Candidate ready for review", "ההצעה מוכנה לסקירה"),
})[stage] ?? stage;

export function projectInstructions(project, signal) {
  const path = "AGENTS.md";
  const call = (operation, args) => engineeringRequest(project, "actions", operation, args, signal);
  const editor = el("textarea", { dir: "auto", rows: 7, disabled: true });
  const status = el("p", { role: "status" });
  const load = button(t("Load instructions", "טעינת הנחיות"), safe(async () => {
    if (editor.value !== original && !window.confirm(t(
      "Replace your unsaved instructions with the saved version?",
      "להחליף את השינויים שטרם נשמרו בגרסה השמורה?",
    ))) return;
    const wasDisabled = editor.disabled;
    let loaded = false;
    editor.disabled = true;
    load.disabled = true;
    save.disabled = true;
    try {
      const { files } = await call("files.list", { prefix: path });
      const source = files.some((file) => file.path === path) ? await call("files.read", { path }) : null;
      digest = source?.sha256 ?? null;
      editor.value = source?.content ?? "";
      original = editor.value;
      loaded = true;
      status.textContent = source ? "" : t("No instructions saved for this project.", "טרם נשמרו הנחיות לפרויקט.");
    } finally {
      editor.disabled = !loaded && wasDisabled;
      load.disabled = false;
      save.disabled = editor.disabled || editor.value === original;
    }
  }));
  let digest = null;
  let original = "";
  const save = button(t("Save project instructions", "שמירת הנחיות הפרויקט"), safe(async () => {
    editor.disabled = load.disabled = save.disabled = true;
    try {
      const result = await call("files.write", { path, expected_sha256: digest, content: editor.value });
      digest = result.sha256;
      original = editor.value;
      status.textContent = t("Project instructions saved.", "הנחיות הפרויקט נשמרו.");
    } finally {
      editor.disabled = load.disabled = false;
      save.disabled = editor.value === original;
    }
  }));
  save.disabled = true;
  editor.addEventListener("input", () => { save.disabled = editor.value === original; });
  return el("details", { class: "conversation-create" },
    el("summary", {}, t("Project instructions", "הנחיות הפרויקט")),
    el("small", { class: "muted" }, t("Relay reads up to 2,000 UTF-8 bytes for project guidance.",
      "Relay קורא עד 2,000 בתים בקידוד UTF-8 לצורך הנחיית הפרויקט.")),
    field(path, editor), actions(load, save), status);
}

export function repositoryReview(project, candidate, admin, signal) {
  const { candidate_id, base_revision, candidate_revision } = candidate;
  const args = { candidate_id, base_revision, candidate_revision };
  const content = el("div", { class: "stack" });
  const read = () => engineeringRequest(project, "actions", "repository.review", args, signal);
  function render(record) {
    if (Object.keys(args).some((key) => record[key] !== args[key]))
      throw Error(t("Candidate revisions changed. Reopen the run.", "גרסאות השינוי השתנו. יש לפתוח את ההרצה מחדש."));
    content.replaceChildren(facts([
      [t("Project", "פרויקט"), project], [t("Candidate ID", "מזהה הצעה"), candidate_id],
      [t("Base revision", "גרסת בסיס"), base_revision], [t("Candidate revision", "גרסת ההצעה"), candidate_revision],
      [t("Review state", "מצב בדיקה"), reviewState(record.status)],
    ]), el("pre", { dir: "ltr", class: "report" }, record.diff));
    if (record.truncated) content.append(el("p", { class: "run-error" },
      t("The diff exceeds the review limit.", "השינויים חורגים ממגבלת התצוגה לבדיקה.")));
    let operation, label;
    if (record.status === "verified" && !record.truncated) {
      operation = "repository.adopt";
      label = t("Approve adoption", "אישור החלת השינויים");
    } else if (record.status === "adopted") {
      operation = "repository.rollback";
      label = t("Approve rollback", "אישור החזרה לגרסה הקודמת");
    }
    if (!admin || !operation) return;
    const confirm = button(label, safe(async () => {
      open.disabled = confirm.disabled = true;
      try {
        const challenge = await engineeringRequest(project, "approval", operation, args, signal);
        if (signal.aborted || challenge.project !== project || challenge.operation !== operation ||
            Object.keys(challenge.arguments ?? {}).length !== Object.keys(args).length ||
            Object.keys(args).some((key) => challenge.arguments?.[key] !== args[key]) ||
            !/^[a-f0-9]{64}$/.test(challenge.approval))
          throw Error(t("The approval does not match the reviewed candidate.", "האישור אינו תואם להצעה שנבדקה."));
        await engineeringRequest(project, "actions", operation, args, signal, challenge.approval);
        render(await read());
      } finally {
        open.disabled = confirm.disabled = false;
      }
    }), "primary");
    content.append(actions(confirm));
  }
  const open = button(t("Review candidate diff", "בדיקת השינויים המוצעים"), safe(async () => {
    open.disabled = true;
    content.replaceChildren();
    try { render(await read()); }
    finally { open.disabled = false; }
  }));
  return el("section", { class: "plan-criteria" }, actions(open), content);
}

function showList(label, items, render) {
  if (!items?.length) return null;
  return el("section", {}, el("h4", {}, label), el("ul", {}, items.map((item) => el("li", { dir: "auto" }, render(item)))));
}

export function repositoryProgress(run, events) {
  const checkpoint = run.steps?.repository?.checkpoint;
  const outcome = run.result?.repository;
  const pack = run.result?.context_pack;
  const update = events.findLast((event) => event.kind === "repository.stage")?.detail;
  if (!checkpoint && !outcome && !pack && !update) return null;
  const current = outcome ?? checkpoint ?? {};
  const limits = update?.limits ?? checkpoint?.limits ?? {};
  const counter = (used, limit) => limit == null ? used : String(used ?? 0) + " / " + limit;
  const review = run.result?.verification ?? checkpoint?.verification;
  const remaining = update?.remaining_tasks ?? current.remaining_tasks ?? [];
  const rows = [
    [t("Stage", "שלב"), pack ? t("Source inspection complete", "חקירת המקור הסתיימה") : stageName(update?.stage ?? checkpoint?.stage)],
    [t("Source revision", "גרסת קוד המקור"), pack?.source_sha256],
    [t("Strategy", "אסטרטגיה"), update?.strategy ?? current.strategy],
    [t("Actions", "פעולות"), counter(update?.actions ?? current.actions, limits.actions)],
    [t("Model calls", "קריאות למודל"), counter(update?.model_calls ?? checkpoint?.model_calls, limits.model_calls)],
    [t("Repairs", "תיקונים"), counter(update?.repairs ?? current.repairs, limits.repairs)],
    [t("Token budget", "תקציב טוקנים"), limits.tokens], [t("Time limit (seconds)", "מגבלת זמן בשניות"), limits.seconds],
  ].filter(([, value]) => value != null);
  const observations = events.filter((event) => event.kind === "repository.observation");
  function testCounts(tests) {
    return facts([
      [t("Tests run", "בדיקות שהורצו"), tests.run], [t("Failures", "כישלונות"), tests.failures],
      [t("Errors", "שגיאות"), tests.errors], [t("Skipped", "בדיקות שדולגו"), tests.skipped],
      ...(tests.expected_failures ? [[t("Expected failures", "כישלונות צפויים"), tests.expected_failures]] : []),
      ...(tests.unexpected_successes ? [[t("Unexpected successes", "הצלחות בלתי צפויות"), tests.unexpected_successes]] : []),
    ]);
  }
  const changes = current.diff?.changes ?? [];
  return el("section", { class: "plan-criteria" },
    el("h3", {}, t("Repository progress", "התקדמות במאגר הקוד")), facts(rows),
    showList(t("Information gaps", "פערי מידע"), pack?.gaps, gap => gap),
    showList(t("Work plan", "תוכנית העבודה"), current.plan, (step) => step),
    showList(t("Remaining tasks", "משימות שנותרו"), remaining, (step) => step),
    observations.length ? el("details", { class: "plan-evidence", "data-repository-receipts": "", "data-plan-section": "repository-receipts" },
      el("summary", {}, t("Action receipts", "תוצאות הפעולות"), " · ", String(observations.length)),
      el("ol", {}, observations.map(({ detail }) => el("li", {}, el("bdi", {}, detail.action),
        detail.ok === true ? t(" · Passed", " · עבר") : detail.ok === false ? t(" · Failed", " · נכשל") : null,
        detail.tests ? testCounts(detail.tests) : null)))) : null,
    review?.tests ? el("section", {}, el("h4", {}, t("Test receipts", "תוצאות הבדיקות")), testCounts(review.tests),
      checkpoint?.verification?.diagnostic && !checkpoint.verification.ok
        ? el("pre", { dir: "auto", class: "report" }, checkpoint.verification.diagnostic) : null) : null,
    changes.length && !outcome?.adoption ? el("details", { class: "plan-evidence", "data-plan-section": "repository-changes" },
      el("summary", {}, t("Proposed changes", "שינויים מוצעים")),
      changes.map((change) => el("section", {}, el("code", { dir: "ltr" }, change.path),
        el("pre", { dir: "ltr", class: "report" }, change.diff))),
      current.diff.truncated || changes.some((change) => change.truncated)
        ? el("p", {}, t("Showing a partial diff.", "מוצג חלק מהשינויים.")) : null) : null,
    showList(t("Model roles", "תפקידי המודל"), current.provenance,
      (call) => [el("bdi", {}, call.role), " · ", el("bdi", {}, call.provider + " / " + call.model),
        call.simulated ? t(" · Simulated", " · הדמיה") : null]));
}
