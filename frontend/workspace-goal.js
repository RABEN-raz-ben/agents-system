import { api, safe, t } from "./app.js";
import { actions, button, el, field } from "./dom.js";
import { availableModes } from "./plan.js";

export function projectPicker(project, chooseProject, choose, signal) {
  const select = el("select", { "aria-label": t("Saved projects", "פרויקטים שמורים"), onchange: () => chooseProject(select.value) },
    el("option", { value: project }, project));
  let after;
  const more = button(t("Load more projects", "טעינת פרויקטים נוספים"), safe(load));
  more.hidden = true;
  const label = field(t("Saved projects", "פרויקטים שמורים"), select);
  async function load(reset = false) {
    if (reset === true) after = null;
    more.disabled = true;
    try {
      const rows = await api("projects?limit=100" + (after ? "&after=" + encodeURIComponent(after) : ""), "GET", undefined, signal);
      if (reset === true) select.replaceChildren(el("option", { value: project }, project));
      for (const row of rows) {
        if (row.id === project) select.options[0].textContent = row.title;
        else select.append(el("option", { value: row.id }, row.title));
      }
      after = rows.length === 100 ? rows.at(-1).id : null;
      more.hidden = !after;
      return rows;
    } finally { more.disabled = false; }
  }
  return {
    node: actions(label, more, button(t("Manage projects", "ניהול פרויקטים"), () => choose("conversations"))),
    selection: async () => {
      try {
        const rows = await load(true);
        const record = rows.find(row => row.id === project);
        if (record || rows.length < 100 || project < rows.at(-1).id) return { record, known: !!record };
        const selected = await api("projects/" + encodeURIComponent(project), "GET", undefined, signal, {allowMissing:true});
        select.options[0].textContent = selected.title;
        return { record: selected, known: true };
      } catch (error) { return { record: null, known: error.status === 404 ? false : null }; }
    },
  };
}

export function goalComposer(project, features, draft, choose, signal) {
  const base = "projects/" + encodeURIComponent(project) + "/conversations";
  const prompt = el("textarea", { required: true, maxlength: 4000, rows: 3, dir: "auto" });
  prompt.value = draft.prompt || "";
  prompt.oninput = () => { draft.prompt = prompt.value; };
  const mode = el("select", { "aria-label": t("Goal execution mode", "מצב ביצוע המשימה") }, availableModes(features).map(([value, label]) => el("option", { value }, label)));
  mode.value = draft.mode || "auto";
  mode.onchange = () => { draft.mode = mode.value; };
  const submit = el("button", { type: "submit", class: "primary" }, t("Start goal", "התחלת משימה"));
  const open = button(t("Open saved conversation", "פתיחת השיחה השמורה"), () => {
    const id = draft.conversation;
    if (id) {
      const seed = draft.prompt ? { id, prompt: draft.prompt, mode: draft.mode || "auto" } : null;
      delete draft.conversation;
      delete draft.error;
      draft.prompt = "";
      choose("conversations", id, seed);
    }
  });
  const status = el("div", { role: "status" });
  function update() {
    if (prompt.value !== (draft.prompt || "")) prompt.value = draft.prompt || "";
    submit.disabled = !!draft.busy || !!draft.conversation;
    prompt.disabled = !!draft.busy;
    mode.disabled = !!draft.busy;
    open.hidden = !draft.conversation || !!draft.busy;
    const hint = draft.busy ? t("Opening your goal…", "המשימה נפתחת…")
      : draft.conversation ? t("Check the saved conversation before submitting again.", "יש לבדוק את השיחה השמורה לפני שליחה נוספת.") : "";
    status.textContent = [draft.error, hint].filter(Boolean).join(" ");
  }
  // A request can complete after a project or language switch. Reconcile its
  // result with the same project's current form without navigating another view.
  draft.refresh = update;
  signal.addEventListener("abort", () => { if (draft.refresh === update) delete draft.refresh; });
  update();
  return el("form", { class: "form workspace-goal", onsubmit: safe(async () => {
    if (draft.busy || draft.conversation || !prompt.value.trim()) return;
    const content = prompt.value.trim(), strategy = mode.value;
    draft.busy = true;
    delete draft.error;
    update();
    try {
      const title = Array.from(content.replace(/\s+/g, " ")).slice(0, 95).join("");
      const thread = await api(base, "POST", { title });
      draft.conversation = thread.id;
      if (signal.aborted) return;
      await api(base + "/" + thread.id + "/messages", "POST", { prompt: content, mode: strategy });
      draft.prompt = "";
      if (!signal.aborted) { delete draft.conversation; choose("conversations", thread.id); }
    } catch (error) {
      // Keep provider and validation feedback in the project that submitted the goal.
      draft.error = error.message;
    } finally {
      draft.busy = false;
      draft.refresh?.();
    }
  }) }, field(t("What is your goal?", "מה המטרה שלך?"), prompt),
  actions(field(t("Goal execution mode", "מצב ביצוע המשימה"), mode), submit, open), status);
}
