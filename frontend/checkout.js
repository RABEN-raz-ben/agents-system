import { safe, t } from "./app.js";
import { actions, button, el, field } from "./dom.js";
import { engineeringRequest } from "./engineering.js";

export function pinnedCheckout(project, admin, signal) {
  const commit = el("input", { dir: "ltr", maxLength: 40, spellcheck: false });
  const source = el("input", { dir: "ltr", maxLength: 48, spellcheck: false });
  const paths = el("textarea", { dir: "ltr", rows: 4, spellcheck: false });
  const query = el("input", { dir: "auto", maxLength: 200 });
  const inventory = el("select", { dir: "ltr", "aria-label": t("Git file", "קובץ Git") });
  const output = el("pre", { class: "tools-output", dir: "auto", role: "status" });
  const controls = el("fieldset", { class: "stack" });
  const call = (op, args, endpoint = "actions", approval) =>
    engineeringRequest(project, endpoint, "checkout." + op, args, signal, approval);
  let cursor = null;
  let request = null;
  let offset = null;
  let approved = null;

  function clearApproval() {
    approved = null;
    confirm.disabled = true;
  }
  function action(name, work) {
    return button(name, safe(async () => {
      controls.disabled = true;
      try { await work(); } finally { controls.disabled = false; }
    }));
  }
  function pin() {
    const value = commit.value.trim();
    if (!/^[a-f0-9]{40}$/.test(value)) throw Error(t("Enter the full Git commit SHA.", "יש להזין SHA מלא של קומיט Git."));
    return value;
  }
  async function read(continuation) {
    clearApproval();
    const args = { commit: pin(), path: inventory.value, offset: continuation ? offset : 0 };
    const result = await call("read", args);
    output.textContent = result.content;
    offset = result.next_offset;
    nextText.disabled = offset == null;
  }
  const readFile = action(t("Read Git file", "קריאת קובץ מ־Git"), () => read(false));
  const nextText = action(t("Next file excerpt", "קטע הקובץ הבא"), () => read(true));
  function clearFile() {
    clearApproval();
    offset = null;
    nextText.disabled = true;
    readFile.disabled = !inventory.value;
    output.textContent = "";
  }
  inventory.onchange = clearFile;
  async function browse(continuation) {
    clearApproval();
    const arg = continuation ? request : { commit: pin(), query: query.value.trim() };
    const seek = arg.query ? "search" : "list";
    const args = { commit: arg.commit, cursor: continuation ? cursor : 0, limit: 24 };
    if (arg.query) args.query = arg.query;
    const result = await call(seek, args);
    request = arg;
    cursor = result.next_cursor;
    nextPage.disabled = cursor == null;
    const rows = result.matches ?? result.files;
    inventory.replaceChildren(...rows.map(row => el("option", { value: row.path },
      row.line ? row.path + " · " + row.line + " · " + row.preview : row.path)));
    clearFile();
    if (!rows.length) output.textContent = t("No results on this page.", "אין תוצאות בעמוד הזה.");
  }
  const nextPage = action(t("Next Git page", "העמוד הבא במאגר"), () => browse(true));
  function reset() {
    request = cursor = null;
    nextPage.disabled = true;
    inventory.replaceChildren();
    clearFile();
  }
  async function review(operation, args) {
    clearApproval();
    const challenge = await call(operation, args, "approval");
    approved = { operation, args, token: challenge.approval };
    output.textContent = JSON.stringify({ project, ...challenge.review }, null, 2);
    confirm.disabled = false;
  }
  const confirm = action(t("Confirm reviewed Git action", "אישור פעולת Git שנבדקה"), async () => {
    const { operation, args, token } = approved;
    reset();
    const result = await call(operation, args, "actions", token);
    output.textContent = JSON.stringify(result, null, 2);
  });
  for (const input of [source, paths, commit, query]) input.oninput = reset;
  reset();
  controls.append(field(t("Git commit SHA", "מזהה קומיט Git"), commit));
  if (admin) controls.append(field(t("Registered repository name", "שם המאגר הרשום"), source),
    action(t("Review repository attachment", "בדיקת חיבור המאגר"), () => review("attach", { commit: pin(), source: source.value.trim() })),
    field(t("Working files (one path per line)", "קבצים לעבודה (נתיב בשורה)"), paths),
    action(t("Review working files", "בדיקת הקבצים לעבודה"), () => review("materialize", {
      commit: pin(), paths: paths.value.split("\n").map(x => x.trim()).filter(Boolean),
    })), confirm);
  controls.append(field(t("Search Git files", "חיפוש בקובצי Git"), query),
    actions(action(t("Browse pinned commit", "עיון בקומיט הנבחר"), () => browse(false)), nextPage),
    field(t("Git file", "קובץ Git"), inventory), actions(readFile, nextText),
    action(t("Run registered project check", "הרצת הבדיקה הרשומה לפרויקט"), async () => {
      clearApproval();
      const args = { commit: pin() };
      output.textContent = t("Running the registered check…", "בדיקת הפרויקט מתבצעת…");
      try {
        const result = await call("run", args);
        output.textContent = JSON.stringify(result, null, 2);
      } catch (error) {
        output.textContent = "";
        throw error;
      }
    }), output);
  const panel = el("details", { class: "panel", hidden: true },
    el("summary", {}, t("Pinned Git repository", "מאגר Git בגרסה קבועה")), controls);
  safe(async () => {
    const { available, checkout } = await call("status", {});
    if (signal.aborted || !available) return;
    if (checkout) {
      source.value = checkout.source;
      commit.value = checkout.commit;
    }
    panel.hidden = false;
  })();
  return panel;
}
