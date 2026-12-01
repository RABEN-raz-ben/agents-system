import { el, field, panel, actions, button, facts } from "./dom.js";
import { api, safe, t, notify } from "./app.js";
import { mountProjectMemory } from "./knowledge-memory.js";
import { toolAction, toolOptions } from "./tool-panels.js";

export function knowledgePage(view, options) {
  const { session } = options;
  if (session.role === "viewer") {
    view.append(
      panel(
        t("Knowledge access", "גישה למאגר הידע"),
        t("An operator key is required.", "נדרש מפתח מפעיל."),
      ),
    );
    return;
  }
  if (!session.features?.memory) {
    void safe(() => documentLibrary(view, options))();
    return;
  }

  const library = el("div");
  const memory = el("div", { hidden: true });
  let unmount;
  const libraryButton = button(t("Project library", "ספריית הפרויקט"), () => show(library));
  const memoryButton = button(t("Project memory", "זיכרון הפרויקט"), () => show(memory));
  function show(section) {
    library.hidden = section !== library;
    memory.hidden = section !== memory;
    libraryButton.setAttribute("aria-pressed", String(!library.hidden));
    memoryButton.setAttribute("aria-pressed", String(!memory.hidden));
    if (section === memory && !unmount) unmount = mountProjectMemory(memory, options);
  }
  view.append(el("nav", { class: "actions knowledge-switch", "aria-label": t("Knowledge views", "תצוגות מאגר הידע") },
    libraryButton, memoryButton), library, memory);
  show(library);
  void safe(() => documentLibrary(library, options))();
  return () => unmount?.();
}

async function documentLibrary(view, { project, agents, session }) {
  const base = "projects/" + encodeURIComponent(project);
  const newLabel = t("New library item", "פריט חדש במאגר");
  const editor = toolAction(newLabel);
  const title = el("input", { required: true, maxlength: 160, dir: "auto" }),
    content = el("textarea", { required: true, maxlength: 64000, dir: "auto" });
  const scope = el(
    "select",
    {},
    [
      ["private", t("Private", "פרטי")],
      ["shared", t("Shared with the team", "משותף לצוות")],
      ["agent", t("Agent-specific", "ייעודי לסוכן")],
    ].map(([v, s]) => el("option", { value: v }, s)),
  );
  const owner = el(
    "select",
    {},
    agents.map((a) => el("option", { value: a.id }, a.label)),
  );
  const ownerField = field(t("Agent", "סוכן"), owner);
  ownerField.hidden = true;
  scope.onchange = () => (ownerField.hidden = scope.value !== "agent");
  const file = el("input", {
    type: "file",
    accept: ".txt,.md,.csv,.json,text/plain",
  });
  let kind = "note",
    editId = null;
  file.onchange = safe(async () => {
    const f = file.files[0];
    if (!f) return;
    if (f.size > 65536)
      throw Error(t("File exceeds 64 KiB.", "הקובץ חורג מ־64 KiB."));
    content.value = new TextDecoder("utf-8", { fatal: true }).decode(
      await f.arrayBuffer(),
    );
    title.value = f.name;
    kind = "document";
  });
  const save = el(
    "button",
    { type: "submit", class: "primary" },
    t("Save to knowledge", "שמירה במאגר"),
  );
  const clearEdit = () => {
    editId = null;
    editor.querySelector("summary").textContent = newLabel;
    title.value = "";
    content.value = "";
    scope.value = "private";
    scope.disabled = false;
    owner.disabled = false;
    ownerField.hidden = true;
    kind = "note";
    file.value = "";
    file.disabled = false;
    save.textContent = t("Save to knowledge", "שמירה במאגר");
  };
  const list = el("div", {}),
    q = el("input", {
      maxlength: 500,
      type: "search",
      placeholder: t("Search knowledge", "חיפוש במאגר"),
      "aria-label": t("Search knowledge", "חיפוש במאגר"),
    });
  const edit = (n) => {
    editId = n.id;
    title.value = n.title;
    content.value = n.content;
    scope.value = n.scope;
    scope.disabled = true;
    owner.value = n.owner;
    owner.disabled = true;
    ownerField.hidden = n.scope !== "agent";
    kind = n.kind;
    file.disabled = true;
    save.textContent = t("Update item", "עדכון פריט");
    editor.open = true;
    editor.querySelector("summary").textContent = t("Edit library item", "עריכת פריט במאגר");
    title.focus();
  };
  const pageSize = 10;
  let requestNumber = 0;
  async function refresh(offset = 0, query = q.value.trim()) {
    const request = ++requestNumber;
    const params = new URLSearchParams(
      query ? { q: query } : { offset, limit: pageSize + 1 },
    );
    const items = await api(base + "/knowledge?" + params);
    if (request !== requestNumber) return;
    const notes = query ? items : items.slice(0, pageSize);
    if (!query && offset > 0 && !notes.length) return refresh(offset - pageSize, query);
    list.replaceChildren(
      ...notes.map((n) =>
        el(
          "details",
          { class: "note" },
          el("summary", {}, el("bdi", {}, n.title), " · ",
            Array.from(scope.options).find((option) => option.value === n.scope)?.textContent || n.scope),
          el("pre", { class: "report", dir: "auto" }, n.content),
          actions(
            button(t("Edit", "עריכה"), () => edit(n)),
            session.role === "admin"
              ? button(
                  t("Delete item", "מחיקת פריט"),
                  safe(async () => {
                    if (
                      !window.confirm(
                        t(
                          "Delete this knowledge item permanently?",
                          "למחוק לצמיתות את הפריט הזה?",
                        ) +
                          "\n" +
                          n.title,
                      )
                    )
                      return;
                    await api(base + "/knowledge/" + n.id + "/delete", "POST", {
                      confirm_id: n.id,
                    });
                    clearEdit();
                    await refresh();
                  }),
                  "danger",
                )
              : null,
          ),
        ),
      ),
    );
    if (!notes.length)
      list.append(
        el(
          "p",
          { class: "muted" },
          query
            ? t("No items match this search. Try a different word.", "לא נמצאו פריטים מתאימים. אפשר לנסות מילת חיפוש אחרת.")
            : t("Add a note or import a document with “New library item”.", "אפשר לשמור הערה או לטעון מסמך דרך ״פריט חדש במאגר״."),
        ),
      );
    if (!query && (offset > 0 || items.length > pageSize))
      list.append(
        actions(
          offset > 0
            ? button(
                t("Previous items", "פריטים קודמים"),
                safe(() => refresh(offset - pageSize, query)),
              )
            : null,
          items.length > pageSize
            ? button(
                t("Next items", "פריטים נוספים"),
                safe(() => refresh(offset + pageSize, query)),
              )
            : null,
        ),
      );
  }
  const form = el(
    "form",
    {
      class: "form",
      onsubmit: safe(async () => {
        const data = { title: title.value, content: content.value };
        if (editId) await api(base + "/knowledge/" + editId, "PUT", data);
        else
          await api(base + "/knowledge", "POST", {
            ...data,
            scope: scope.value,
            owner: owner.value,
            kind,
          });
        clearEdit();
        editor.open = false;
        editor.querySelector("summary").focus();
        await refresh();
        notify(t("Saved", "נשמר"));
      }),
    },
    field(t("Title", "כותרת"), title),
    field(t("Text", "תוכן"), content),
    field(t("Import UTF-8 text", "טעינת מסמך UTF-8"), file),
    field(t("Visibility", "הרשאת קריאה"), scope),
    ownerField,
    actions(save, button(t("Clear", "ניקוי"), clearEdit)),
  );
  const exportBtn = button(
    t("Export JSON", "ייצוא JSON"),
    safe(async () => {
      const data = await api(base + "/export"),
        url = URL.createObjectURL(
          new Blob([JSON.stringify(data, null, 2)], {
            type: "application/json",
          }),
        );
      const a = el("a", { href: url, download: project + "-knowledge.json" });
      a.click();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }),
  );
  editor.append(form);
  view.append(panel(
    t("Project library", "ספריית הפרויקט"),
    el("form", { class: "actions tool-search", onsubmit: safe(() => refresh()) },
      q, el("button", {}, t("Search", "חיפוש"))),
    editor, list, exportBtn,
  ));
  await refresh();
}

export async function operationsPage(view, { project, session, redraw, sectionTarget }) {
  function focus(section) {
    if (section && view.isConnected) { section.tabIndex = -1; section.focus(); }
  }
  const [metric, ready] = await Promise.all([api("metrics"), api("readiness").catch(() => null)]);
  const schedulerReady = ready?.scheduler?.ready;
  const service = panel(t("Service status", "מצב השירותים"),
    el("div", { class: "service-state" },
      el("strong", {}, t("Scheduler", "מתזמן")),
      el("span", { class: "badge " + (schedulerReady === true ? "completed" : "failed") },
        schedulerReady === true ? t("Ready", "זמין") : t("Unavailable", "אינו זמין"))),
    facts([
      [t("Running", "בביצוע"), ready?.scheduler?.running],
      [t("Queued", "בתור"), ready?.scheduler?.queued],
      [t("Model provider", "ספק מודל"), session.models.provider],
    ]));
  const left = el(
    "div",
    { class: "stack" },
    panel(
      t("Process measurements", "מדדי התהליך"),
      facts([
        [t("Peak memory", "שיא זיכרון"), metric.process_peak_rss_mib + " MiB"],
        [t("CPU time", "זמן מעבד"), metric.cpu_seconds + " s"],
        [t("Logical CPUs", "מעבדים לוגיים"), metric.cpu_count],
        [t("1-minute load", "עומס בדקה"), metric.load_1m],
      ]),
      button(t("Resample", "דגימה מחדש"), redraw),
    ),
  );
  const cfg = session.models;
  const right = el(
    "div",
    { class: "stack" },
    panel(
      t("Model configuration", "תצורת מודלים"),
      facts([
        [t("Default provider", "ספק ברירת מחדל"), cfg.provider],
        [t("Local model", "מודל מקומי"), cfg.models.local],
      ]),
      toolOptions(t("Model routing and limits", "ניתוב מודלים ומגבלות"), facts([
        [t("Role models", "מודלים לפי סוכן"), JSON.stringify(cfg.local_models)],
        [t("Fallback", "ספק גיבוי"), cfg.fallback || "—"],
        [t("Routing overrides", "דריסות ניתוב"), JSON.stringify(cfg.routes)],
        [
          t("Task timeout", "זמן למשימה"),
          session.limits.timeout_seconds + " s",
        ],
        [t("Task tokens", "טוקנים למשימה"), session.limits.max_tokens],
      ]),
      el(
        "p",
        { class: "muted" },
        t(
          "Edit .env on the host and restart to apply model settings.",
          "הגדרות המודל נקבעות בקובץ ‎.env ונכנסות לתוקף בהפעלה מחדש.",
        ),
      )),
    ),
  );
  view.append(el("div", { class: "stack operations-layout" }, service,
    el("div", { class: "cols" }, left, right)));
  if (sectionTarget === "models") focus(right.querySelector("h2"));
  if (session.role === "viewer") return;
  const base = "projects/" + encodeURIComponent(project) + "/files",
    path = el("input", {
      required: true,
      dir: "ltr",
      placeholder: "notes.txt",
    });
  const text = el("textarea", { dir: "auto", maxlength: 64000 });
  const fileArgs = () => {
    if (!path.reportValidity())
      throw Error(t("Enter a file path", "יש להזין נתיב קובץ"));
    return { path: path.value };
  };
  left.append(
    panel(
      t("Workspace files", "קובצי הפרויקט"),
      el(
        "div",
        { class: "form" },
        field(t("Relative path", "נתיב יחסי"), path),
        field(t("Text", "תוכן"), text),
        actions(
          button(
            t("Create", "יצירה"),
            safe(async () => {
              await api(base, "POST", { ...fileArgs(), content: text.value });
              notify(t("File created", "הקובץ נוצר"));
            }),
          ),
          button(
            t("Read", "קריאה"),
            safe(async () => {
              text.value = (
                await api(base + "/read", "POST", fileArgs())
              ).content;
            }),
          ),
          button(
            t("Request deletion", "בקשת מחיקה"),
            safe(async () => {
              await api(base + "/deletion-requests", "POST", fileArgs());
              redraw();
            }),
            "danger",
          ),
        ),
      ),
    ),
  );
  const approvals = await api(
    "approvals?project=" + encodeURIComponent(project),
  );
  const rows = approvals.map((a) =>
    el(
      "div",
      { class: "note" },
      el("strong", { dir: "auto" }, a.path),
      el("div", { class: "muted" }, ({
        pending: t("Awaiting review", "ממתין לבדיקה"),
        executing: t("Deleting", "בתהליך מחיקה"),
        executed: t("Deleted", "נמחק"),
        expired: t("Expired", "פג תוקף"),
        failed: t("Deletion failed", "המחיקה נכשלה"),
        rejected: t("Rejected", "נדחה"),
      })[a.status] || a.status, " · ", el("bdi", {}, a.actor)),
      a.status === "pending" && session.role === "admin"
        ? actions(
            ...[true, false].map((approve) =>
              button(
                approve
                  ? t("Approve deletion", "אישור מחיקה")
                  : t("Reject", "דחייה"),
                safe(async () => {
                  if (
                    approve &&
                    !window.confirm(
                      t("Delete the bound file?", "למחוק את הקובץ המבוקש?") +
                        "\n" +
                        a.path,
                    )
                  )
                    return;
                  await api("approvals/" + a.id, "POST", { approve });
                  redraw();
                }),
              ),
            ),
          )
        : null,
    ),
  );
  right.prepend(
    panel(
      t("File approvals", "אישורי קבצים"),
      ...(rows.length
        ? rows
        : [
            el(
              "p",
              { class: "muted" },
              t("No requests for this project.", "אין בקשות לפרויקט הזה."),
            ),
          ]),
    ),
  );
  if (sectionTarget === "approvals") focus(right.lastElementChild.querySelector("h2"));
  if (session.role === "admin") {
    const audit = await api("audit");
    left.append(
      panel(
        t("Audit log", "יומן ביקורת"),
        el(
          "ol",
          { class: "events" },
          audit
            .slice(0, 25)
            .map((a) =>
              el(
                "li",
                {},
                a.action +
                  " · " +
                  a.actor +
                  " · " +
                  new Date(a.created_at).toLocaleTimeString(),
              ),
            ),
        ),
      ),
    );
  }
}
