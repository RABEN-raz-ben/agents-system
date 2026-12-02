import { safe, t } from "./app.js";
import { actions, brokerLink, button, el, facts, field, panel } from "./dom.js";
import { engineeringRequest } from "./engineering.js";
import { developmentEnvironment } from "./development.js";
import { managedApplication } from "./application.js";
import { pinnedCheckout } from "./checkout.js";

function sourceBrowser(call) {
  const files = el("select", { dir: "ltr" });
  const output = el("div", { class: "tools-output", role: "status" });
  const read = button(t("Read selected file", "קריאת הקובץ הנבחר"), safe(async () => {
    const path = files.value;
    if (!path) return;
    read.disabled = true;
    try {
      const file = await call("files.read", { path, start: 1, limit: 100 });
      if (path === files.value) output.replaceChildren(
        facts([[t("File", "קובץ"), file.path], ["SHA-256", file.sha256]]),
        el("pre", { dir: "auto" }, file.content));
    } finally { read.disabled = !files.value; }
  }));
  read.disabled = true;
  files.onchange = () => { output.replaceChildren(); };
  const list = button(t("List source files", "הצגת קובצי המקור"), safe(async () => {
    list.disabled = read.disabled = true;
    try {
      const result = await call("files.list", {});
      files.replaceChildren(...result.files.map(file => el("option", { value: file.path }, file.path)));
      output.textContent = result.files.length ? t("Read up to 100 lines from the selected file.", "ניתן לקרוא עד 100 שורות מהקובץ הנבחר.")
        : t("No managed source files.", "אין קובצי מקור מנוהלים.");
    } finally { list.disabled = false; read.disabled = !files.value; }
  }));
  return panel(t("Managed source files", "קובצי מקור מנוהלים"), actions(list, field(t("Source file", "קובץ מקור"), files), read), output);
}

function terminal(call) {
  const commands = [["python", "--version"], ["node", "--version"], ["python", "-m", "unittest", "discover"]];
  const select = el("select", { dir: "ltr", "aria-label": t("Terminal check", "בדיקת מסוף") }, commands.map((cmd, index) => el("option", { value: index }, cmd.join(" "))));
  const output = el("div", { class: "tools-output", role: "status" });
  const run = button(t("Run selected check", "הרצת הבדיקה הנבחרת"), safe(async () => {
    run.disabled = true;
    output.textContent = t("Running in the project sandbox…", "הבדיקה מתבצעת בסביבה המבודדת של הפרויקט…");
    try {
      const result = await call("terminal.run", { argv: commands[select.selectedIndex] });
      output.replaceChildren(el("code", { dir: "ltr" }, result.argv.join(" ")),
        facts([[t("Exit code", "קוד יציאה"), result.exit_code], [t("Duration", "משך"), result.duration_ms + " ms"]]),
        el("pre", { dir: "auto" }, [result.stdout, result.stderr].filter(Boolean).join("\n")));
    } catch (error) {
      output.replaceChildren();
      throw error;
    } finally { run.disabled = false; }
  }));
  return panel(t("Sandbox terminal", "מסוף הסביבה המבודדת"), actions(field(t("Terminal check", "בדיקת מסוף"), select), run), output);
}

function exportsPanel(call) {
  const result = el("div", { role: "status" });
  const create = button(t("Prepare source ZIP", "הכנת ארכיון קוד המקור"), safe(async () => {
    create.disabled = true;
    result.replaceChildren();
    try {
      const artifact = await call("artifact.export", {});
      result.replaceChildren(facts([[t("Files", "קבצים"), artifact.files], ["SHA-256", artifact.sha256]]));
      const link = brokerLink(artifact.download_url, "d", t("Download source ZIP", "הורדת ארכיון קוד המקור"));
      if (link) result.append(link);
    } finally { create.disabled = false; }
  }));
  return panel(t("Source artifacts", "תוצרי קוד מקור"), create, result);
}

export function projectTools(view, { project, session, sectionTarget }) {
  const lifecycle = new AbortController();
  const call = (op, args) => engineeringRequest(project, "actions", op, args, lifecycle.signal);
  const admin = session.role === "admin";
  const rows = {};
  if (session.role !== "viewer") {
    if (session.features.engineering) Object.assign(rows, {
      source: sourceBrowser(call), checkout: pinnedCheckout(project, admin, lifecycle.signal),
      terminal: terminal(call), artifacts: exportsPanel(call),
    });
    if (session.features.development) rows.environment = developmentEnvironment(project, admin, lifecycle.signal);
    if (session.features.application) rows.preview = managedApplication(project, admin, lifecycle.signal);
  }
  view.append(el("div", { class: "stack" }, Object.values(rows)));
  const target = rows[sectionTarget];
  if (target) {
    if (target.tagName === "DETAILS") target.open = true;
    const heading = target.querySelector("h2,summary");
    heading.tabIndex = -1;
    requestAnimationFrame(() => { if (target.isConnected) heading.focus(); });
  }
  return () => lifecycle.abort();
}
