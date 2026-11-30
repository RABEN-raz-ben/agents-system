import { actions, button, el, field, panel } from "./dom.js";
import { api, notify, safe, t } from "./app.js";

export async function recipesPage(view, { project, session, agents }) {
  if (session.role === "viewer") {
    view.append(
      panel(
        t("Saved tasks", "משימות שמורות"),
        t("An operator key is required.", "נדרש מפתח מפעיל."),
      ),
    );
    return;
  }

  const base = "projects/" + encodeURIComponent(project) + "/recipes";
  const title = el("input", { required: true, maxlength: 120, dir: "auto" });
  const prompt = el("textarea", {
    required: true,
    maxlength: 4000,
    dir: "auto",
  });
  const workerList = agents.filter((agent) => agent.id !== "manager");
  const checks = workerList.map((agent) =>
    el("input", { type: "checkbox", value: agent.id }),
  );
  const workerField = el(
    "details",
    {},
    el("summary", {}, t("Assign workers", "בחירת עובדים")),
    ...workerList.map((agent, i) =>
      el("label", { class: "row" }, checks[i], agent.label),
    ),
    el(
      "p",
      { class: "muted" },
      t("Leave empty for automatic assignment.", "השאירו ריק לבחירה אוטומטית."),
    ),
  );
  const save = el("button", { type: "submit", class: "primary" });
  const items = el("div");
  const result = el("p", { role: "status", class: "muted" });
  let editing = null;

  function edit(recipe = null) {
    editing = recipe?.id || null;
    title.value = recipe?.title || "";
    prompt.value = recipe?.prompt || "";
    for (const check of checks)
      check.checked = recipe?.workers?.includes(check.value) || false;
    save.textContent = editing
      ? t("Update recipe", "עדכון התבנית")
      : t("Save recipe", "שמירת תבנית");
    if (editing) title.focus();
  }
  edit();

  async function refresh() {
    const recipes = await api(base);
    items.replaceChildren(
      ...recipes.map((recipe) => {
        const run = button(
          t("Run task", "הפעלת משימה"),
          safe(async () => {
            run.disabled = true;
            try {
              const task = await api(base + "/" + recipe.id + "/run", "POST");
              result.textContent =
                t("Submitted to the task desk", "נשלחה לשולחן המשימות") +
                " · " +
                task.id;
            } finally {
              run.disabled = false;
            }
          }),
          "primary",
        );
        const remove =
          session.role === "admin"
            ? button(
                t("Delete", "מחיקה"),
                safe(async () => {
                  if (
                    !confirm(
                      t(
                        "Delete this saved recipe?",
                        "למחוק את התבנית השמורה?",
                      ) +
                        "\n" +
                        recipe.title,
                    )
                  )
                    return;
                  await api(base + "/" + recipe.id + "/delete", "POST", {
                    confirm_id: recipe.id,
                  });
                  if (editing === recipe.id) edit();
                  await refresh();
                }),
                "danger",
              )
            : null;
        return el(
          "details",
          { class: "note" },
          el("summary", { dir: "auto" }, recipe.title),
          el("pre", { class: "report", dir: "auto" }, recipe.prompt),
          el(
            "p",
            { class: "muted" },
            t("Workers", "עובדים") +
              " · " +
              (recipe.workers?.join(", ") || t("Automatic", "בחירה אוטומטית")),
          ),
          el(
            "details",
            {},
            el("summary", {}, t("Local trigger command", "פקודת הפעלה מקומית")),
            el(
              "pre",
              { class: "report", dir: "ltr" },
              `.venv/bin/python -m integrations.recipes ${project} ${recipe.id}`,
            ),
          ),
          actions(
            run,
            button(t("Edit", "עריכה"), () => edit(recipe)),
            remove,
          ),
        );
      }),
    );
    if (!recipes.length)
      items.append(
        el(
          "p",
          { class: "muted" },
          t(
            "No saved tasks in this project.",
            "אין משימות שמורות בפרויקט הזה.",
          ),
        ),
      );
  }

  const form = el(
    "form",
    {
      class: "form",
      onsubmit: safe(async () => {
        const workers = checks
          .filter((check) => check.checked)
          .map((check) => check.value);
        if (workers.length > session.limits.max_workers) {
          throw Error(
            t("Worker limit exceeded", "נבחרו יותר מדי עובדים") +
              " · " +
              session.limits.max_workers,
          );
        }
        save.disabled = true;
        try {
          const value = {
            title: title.value,
            prompt: prompt.value,
            workers: workers.length ? workers : null,
          };
          await api(
            editing ? base + "/" + editing : base,
            editing ? "PUT" : "POST",
            value,
          );
          edit();
          await refresh();
          notify(t("Recipe saved", "התבנית נשמרה"));
        } finally {
          save.disabled = false;
        }
      }),
    },
    field(t("Name", "שם"), title),
    field(t("Task for the manager", "משימה לסוכן המנהל"), prompt),
    workerField,
    actions(
      save,
      button(t("Clear", "ניקוי"), () => edit()),
    ),
  );
  view.append(
    el(
      "div",
      { class: "cols" },
      panel(t("Saved tasks", "משימות שמורות"), result, items),
      panel(t("Task recipe", "תבנית משימה"), form),
    ),
  );
  await refresh();
}
