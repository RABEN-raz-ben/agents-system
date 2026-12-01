import { actions, button, el, facts, field, panel } from "./dom.js";
import { api, notify, safe, t } from "./app.js";
import { toolAction, toolOptions } from "./tool-panels.js";

const PAGE_SIZE = 16;
const UPLOAD_BYTES = 192 * 1024;
const CATEGORIES = {
  message: ["Conversation message", "הודעה משיחה"],
  requirement: ["Requirement", "דרישה"],
  decision: ["Decision", "החלטה"],
  constraint: ["Constraint", "אילוץ"],
  issue: ["Known issue", "בעיה ידועה"],
  completed_work: ["Completed work", "עבודה שהושלמה"],
  preference: ["Preference", "העדפה"],
  workflow: ["Workflow", "תהליך עבודה"],
  solution: ["Solution", "פתרון"],
  pattern: ["Code pattern", "דפוס קוד"],
  lesson: ["Lesson", "לקח"],
  document: ["Document", "מסמך"],
  repository: ["Repository file", "קובץ מאגר"],
};
const TRUST = {
  user_recorded: ["Recorded by user", "תועד בידי המשתמש"],
  user_approved: ["Approved by user", "אושר בידי המשתמש"],
  observed: ["Observed", "תצפית"],
  model_assumption: ["Model assumption", "הנחת מודל"],
  untrusted: ["Untrusted source", "מקור לא מהימן"],
};
const STATUS = {
  active: ["Active", "פעיל"],
  stale: ["Stale", "לא עדכני"],
};
const SOURCE = {
  conversation: ["Saved conversation message", "הודעה שנשמרה משיחה"],
  manual: ["Manual entry", "רשומה ידנית"],
  upload: ["Uploaded file", "קובץ שהועלה"],
  repository: ["Managed repository", "מאגר מנוהל"],
  run: ["Run evidence", "ראיות מהרצה"],
  reference: ["Reviewed project memory", "רשומת זיכרון שנבדקה"],
};
const METHOD = {
  lexical: ["Lexical search", "חיפוש מילולי"],
  bilingual_lexical: ["Bilingual vocabulary search", "חיפוש במונחים דו־לשוניים"],
  hybrid: ["Hybrid search", "חיפוש משולב"],
  lexical_fallback: ["Lexical fallback", "חיפוש מילולי במקום חיפוש משולב"],
};
const label = (dictionary, value) => dictionary[value] ? t(...dictionary[value]) : (value || "—");
const muted = (en, he) => el("p", { class: "muted" }, t(en, he));
const readOnlyText = (value) => el("pre", { class: "report", dir: "auto" }, value);
const submit = (en, he) => el("button", { type: "submit", class: "primary" }, t(en, he));

function select(dictionary, keys, all) {
  return el("select", {},
    all && el("option", { value: "" }, t(...all)),
    keys.map((key) => el("option", { value: key }, label(dictionary, key))),
  );
}

function busy(control, handler) {
  return safe(async (event) => {
    if (control.disabled) return;
    control.disabled = true;
    try {
      await handler(event);
    } finally {
      control.disabled = false;
    }
  });
}

function toggle(en, he, checked = false) {
  const input = el("input", { type: "checkbox", checked });
  return [input, el("label", { class: "memory-check" }, input, t(en, he))];
}

function timestamp(value) {
  const date = new Date(value);
  return value && Number.isFinite(date.getTime()) ? date.toLocaleString(t("en", "he")) : "—";
}

function decimalScore(score) {
  return typeof score === "number" ? score.toLocaleString(t("en", "he"), { maximumFractionDigits: 3 }) : null;
}

function itemMeta(item) {
  return el("span", { class: "actions memory-meta" },
    el("span", { class: "badge" }, label(CATEGORIES, item.category)),
    el("span", { class: "badge" }, label(TRUST, item.trust)),
    item.status === "stale" && el("span", { class: "badge queued" }, label(STATUS, item.status)),
    item.conflict && el("span", { class: "badge failed" }, t("Conflict", "סתירה")),
  );
}

function itemFacts(item) {
  const origin = item.source || {};
  const details = facts([
    [t("Revision", "גרסה"), item.revision],
    [t("Status", "מצב"), label(STATUS, item.status)],
    [t("Model context allowed", "מותר לשימוש בהקשר למודל"), item.model_context ? t("Yes", "כן") : t("No", "לא")],
    [t("Topic key", "מפתח נושא"), item.key],
    [t("Source", "מקור"), label(SOURCE, origin.kind)],
    [t("Source reference", "הפניה למקור"), origin.locator],
    ...(origin.revision ? [[t("Source revision", "גרסת המקור"), origin.revision]] : []),
    ...(origin.format ? [[t("Source format", "פורמט המקור"), origin.format]] : []),
    ...(origin.truncated ? [[t("Stored coverage", "היקף השמירה"), t("Bounded excerpt", "קטע מוגבל")]] : []),
    ...(origin.sha256 ? [["SHA-256", origin.sha256]] : []),
    [t("Created", "נוצר"), timestamp(item.created_at)],
    [t("Updated", "עודכן"), timestamp(item.updated_at)],
  ]);
  for (const value of details.querySelectorAll("dd")) value.dir = "auto";
  return details;
}

function editor({ item, admin, save, cancel, source }) {
  const manual = source ? ["pattern", "decision", "solution", "lesson", "workflow"] :
    Object.keys(CATEGORIES).filter((key) => !["message", "document", "repository"].includes(key) && (key !== "preference" || admin));
  const category = select(CATEGORIES, manual);
  if (item) category.value = item.category;
  const title = el("input", { required: true, maxlength: 256, dir: "auto", value: item?.title });
  const content = el("textarea", { required: true, maxlength: 49152, dir: "auto" });
  content.value = item?.content ?? "";
  const key = el("input", { maxlength: 96, dir: "auto", value: item?.key, spellcheck: "false" });
  const status = select(STATUS, Object.keys(STATUS));
  if (item) status.value = item.status;
  const [modelContext, contextField] = toggle(
    "Allow use in model context", "לאפשר שימוש בהקשר למודל", item?.model_context,
  );
  const [approve, approvalField] = toggle(
    "Approve this as a standing preference", "לאשר כהעדפה קבועה",
  );
  const [assumption, assumptionField] = toggle(
    "Label as a model assumption", "לסמן כהנחת מודל",
  );
  function categoryFields() {
    const preference = (item?.category || category.value) === "preference";
    approvalField.hidden = !preference;
    approve.required = preference;
    assumptionField.hidden = preference || Boolean(item);
  }
  category.onchange = categoryFields;
  categoryFields();

  const saveButton = item ? submit("Save revision", "שמירת גרסה") : submit("Add memory", "הוספה לזיכרון");
  const editText = !item || ["manual", "reference"].includes(item.source?.kind);
  title.readOnly = content.readOnly = key.readOnly = !editText;
  return el("form", {
    class: "form",
    onsubmit: busy(saveButton, async () => {
      const body = {
        title: editText ? title.value.trim() : item.title,
        content: editText ? content.value.trim() : item.content,
        key: editText ? key.value.trim() : item.key,
        model_context: modelContext.checked,
      };
      if (item) Object.assign(body, { status: status.value, expected_revision: item.revision });
      else {
        body.category = category.value;
        if (assumption.checked && category.value !== "preference") body.trust = "model_assumption";
      }
      if (approve.checked && !approvalField.hidden) body.approve = true;
      if (source) body.anchor = { id: source.id, revision: source.revision };
      await save(body);
    }),
  },
    !item && field(t("Category", "קטגוריה"), category),
    field(t("Memory title", "כותרת זיכרון"), title),
    field(t("Memory text", "תוכן הזיכרון"), content),
    field(t("Topic key (optional)", "מפתח נושא (לא חובה)"), key),
    item && field(t("Status", "מצב"), status),
    assumptionField,
    contextField,
    approvalField,
    actions(saveButton, cancel && button(t("Cancel edit", "ביטול עריכה"), cancel)),
  );
}

async function fileBase64(file) {
  if (!file || !file.size || file.size > UPLOAD_BYTES)
    throw Error(t("Select a nonempty file up to 192 KiB.", "יש לבחור קובץ שאינו ריק בגודל עד 192 KiB."));
  const bytes = new Uint8Array(await file.arrayBuffer());
  let raw = "";
  for (let offset = 0; offset < bytes.length; offset += 8192)
    raw += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  return btoa(raw);
}

export function memorySources(memory) {
  if (!memory?.items?.length) return null;
  const sourceLabel = t("Project memory sources", "מקורות מזיכרון הפרויקט");
  return el("details", { class: "memory-sources", "data-plan-section": "memory-sources" },
    el("summary", {}, sourceLabel + " · " + memory.items.length),
    memory.method && el("p", { class: "muted" }, label(METHOD, memory.method)),
    el("ul", {},
      memory.items.map((item) => el("li", {},
        el("strong", { dir: "auto" }, item.title),
        itemMeta(item),
        facts([
          [t("Reference", "הפניה"), item.reference ?? item.id],
          [t("Use", "שימוש"), item.referenced ? t("Cited in the answer", "צוטט בתשובה") : t("Retrieved", "נשלף")],
          [t("Revision", "גרסה"), item.revision],
          ...(decimalScore(item.score) == null ? [] : [[t("Relevance", "רלוונטיות"), decimalScore(item.score)]]),
          [t("Source", "מקור"), item.source?.locator ?? label(SOURCE, item.source?.kind)],
          ...(item.label ? [[t("Source section", "חלק במקור"), item.label]] : []),
        ]),
        item.excerpt && readOnlyText(item.excerpt),
      )),
    ),
  );
}

export function mountProjectMemory(view, { project, session }) {
  const admin = session.role === "admin";
  const base = "projects/" + encodeURIComponent(project) + "/memory";
  const page = new AbortController();
  const live = () => !page.signal.aborted && view.isConnected;
  const call = (path = "", method = "GET", body, signal = page.signal, options) => api(base + path, method, body, signal, options);
  let listAbort, detailAbort, offset = 0, selected = null;
  const query = el("input", { type: "search", maxlength: 500, dir: "auto" });
  const category = select(CATEGORIES, Object.keys(CATEGORIES), ["All categories", "כל הקטגוריות"]);
  const trust = select(TRUST, Object.keys(TRUST), ["All trust levels", "כל רמות האמון"]);
  const status = select(STATUS, Object.keys(STATUS), ["Any status", "כל המצבים"]);
  const [rerank, rerankField] = toggle("Rerank search results", "לדרג מחדש את תוצאות החיפוש");
  status.value = "active";
  const list = el("div", { class: "memory-results" });
  const detail = el("div", { class: "stack memory-detail" });
  const meta = el("div", { class: "muted memory-list-meta", role: "status" });
  const tools = el("div", { class: "memory-tools" });
  const activity = el("div", { class: "muted", role: "status" });
  const search = submit("Search memory", "חיפוש בזיכרון");
  const previous = button(t("Previous results", "תוצאות קודמות"), safe(() => load(offset - PAGE_SIZE)));
  const next = button(t("More results", "תוצאות נוספות"), safe(() => load(offset + PAGE_SIZE)));
  previous.hidden = next.hidden = true;
  let filters = {};

  function closeItem() {
    detailAbort?.abort();
    const previous = list.querySelector('[aria-pressed="true"]');
    selected = null;
    detail.replaceChildren();
    for (const row of list.children) row.setAttribute("aria-pressed", "false");
    previous?.focus();
  }

  async function openItem(id) {
    detailAbort?.abort();
    const request = new AbortController();
    detailAbort = request;
    const signal = AbortSignal.any([page.signal, request.signal]);
    selected = id;
    for (const row of list.children) row.setAttribute("aria-pressed", String(row.dataset.memoryId === id));
    detail.replaceChildren(muted("Loading provenance…", "המקור וההיסטוריה נטענים…"));
    const path = "/" + encodeURIComponent(id);
    const item = await call(path, "GET", undefined, signal);
    if (!live() || signal.aborted) return;
    const isPreference = item.category === "preference";
    const controls = actions(button(t("Close record", "סגירת רשומה"), closeItem));
    const card = panel(item.title, itemMeta(item), readOnlyText(item.content), itemFacts(item));
    card.querySelector("h2").dir = "auto";
    const editPanel = el("div");
    const canEdit = admin || !isPreference;
    if (item.conflict) card.append(muted(
      "Another active memory uses the same topic key with different content.",
      "רשומת זיכרון פעילה אחרת משתמשת באותו מפתח נושא עם תוכן שונה.",
    ));
    if (canEdit) controls.prepend(button(t("Edit memory", "עריכת זיכרון"), safe(async () => {
      let source;
      if (item.source.kind === "reference") {
        try { source = await call("/" + encodeURIComponent(item.source.locator), "GET", undefined, signal, {allowMissing:true}); }
        catch (error) { if (error.status !== 404) throw error; }
        if (!live() || signal.aborted) return;
        if (source?.status !== "active" || source.conflict) source = undefined;
      }
      editPanel.replaceChildren(editor({
        item, admin, source,
        cancel: () => editPanel.replaceChildren(),
        save: async (body) => {
          try {
            await call(path, "PUT", body, signal);
          } catch (error) {
            if (error.status === 409) throw Error(t(
              "This memory changed. Reopen it before saving.",
              "רשומת הזיכרון השתנתה. יש לפתוח אותה מחדש לפני השמירה.",
            ));
            throw error;
          }
          if (!live() || signal.aborted) return;
          await load(offset);
          await openItem(id);
          if (live()) notify(t("Revision saved", "הגרסה נשמרה"));
        },
      }));
      if (source) editPanel.prepend(panel(source.title, readOnlyText(source.content), itemFacts(source)));
      editPanel.querySelector("input:not([readonly])")?.focus();
    })));
    if (canEdit && !item.conflict && item.status === "active" && item.source.kind !== "reference") {
      controls.append(button(t("Record a memory from this source", "תיעוד רשומה על סמך מקור זה"), () => {
        editPanel.replaceChildren(editor({ admin, source: item, cancel: () => editPanel.replaceChildren(),
          save: async (body) => {
            const added = await call("", "POST", body, signal);
            if (!live() || signal.aborted) return;
            await load();
            await openItem(added.id);
          },
        }));
      }));
    }
    if (admin) {
      const confirmation = el("div", { hidden: true, class: "memory-confirmation" });
      const remove = button(t("Delete memory", "מחיקת זיכרון"), () => {
        confirmation.hidden = false;
        confirmation.querySelector("button").focus();
      }, "danger");
      const confirm = button(t("Confirm deletion", "אישור מחיקה"), null, "danger");
      confirm.onclick = busy(confirm, async () => {
        await call(path, "DELETE", { confirm_id: id, expected_revision: item.revision }, signal);
        if (!live() || signal.aborted) return;
        closeItem();
        await load(offset);
        if (live()) notify(t("Memory deleted", "רשומת הזיכרון נמחקה"));
      });
      confirmation.append(
        muted("Delete this memory and its revision history?", "למחוק את הרשומה ואת היסטוריית הגרסאות שלה?"),
        actions(confirm, button(t("Keep memory", "שמירת הרשומה"), () => {
          confirmation.hidden = true;
          remove.focus();
        })),
      );
      controls.append(remove);
      card.append(controls, confirmation);
    } else card.append(controls);
    const revisions = (item.revisions || []).filter((version) => version.revision !== item.revision);
    const history = revisions.length ? el("details", { class: "memory-history" },
      el("summary", {}, t("Revision history", "היסטוריית גרסאות") + " · " + revisions.length),
      revisions.map((version) => el("details", { class: "note" },
        el("summary", { dir: "auto" }, t("Revision", "גרסה") + " " + version.revision + " · " + version.title),
        readOnlyText(version.content),
        itemFacts(version),
      )),
    ) : null;
    if (history) card.append(history);
    card.append(editPanel);
    detail.replaceChildren(card);
    card.scrollIntoView({ block: "nearest" });
  }

  async function load(position = 0) {
    listAbort?.abort();
    listAbort = new AbortController();
    const signal = AbortSignal.any([page.signal, listAbort.signal]);
    const params = new URLSearchParams({ ...filters, limit: PAGE_SIZE, offset: Math.max(0, position) });
    let data;
    try {
      data = await call("?" + params, "GET", undefined, signal, {allowMissing:true});
    } catch (error) {
      if (error.status !== 404) throw error;
      if (live()) {
        list.replaceChildren(muted("Create this project in Conversations to add memory.", "יש ליצור את הפרויקט במסך השיחות כדי להוסיף זיכרון."));
        closeItem();
        tools.hidden = true;
      }
      return;
    }
    if (!live() || signal.aborted) return;
    tools.hidden = false;
    offset = Math.max(0, position);
    if (offset && !data.items.length && data.total <= offset) return load(Math.max(0, offset - PAGE_SIZE));
    meta.textContent = t("Matches", "תוצאות") + " · " + data.total +
      (filters.q && data.method ? " · " + label(METHOD, data.method) : "");
    list.replaceChildren(...data.items.map((item) => {
      const score = decimalScore(item.score);
      return el("button", {
        type: "button", class: "item memory-result", "data-memory-id": item.id,
        "aria-pressed": String(selected === item.id), onclick: safe(() => openItem(item.id)),
      },
        el("strong", { dir: "auto" }, item.title),
        itemMeta(item),
        score == null ? null : el("small", { class: "muted" }, t("Relevance", "רלוונטיות") + " · " + score),
        item.excerpt && el("span", { class: "muted memory-hit-excerpt", dir: "auto" }, item.excerpt.slice(0, 240)),
      );
    }));
    if (!data.items.length) {
      const filtered = filters.q || filters.category || filters.trust || (filters.status && filters.status !== "active");
      list.append(filtered
        ? muted("No matching memories. Try another word or change the filters.", "לא נמצאו רשומות מתאימות. אפשר לנסות מילה אחרת או לשנות את המסננים.")
        : muted("No active memories. Add a memory or import a project document.", "אין רשומות זיכרון פעילות. אפשר להוסיף רשומה או לייבא מסמך מהפרויקט."));
    }
    previous.hidden = offset === 0;
    next.hidden = offset + data.items.length >= data.total || !data.items.length;
    renderTools(data.capabilities || {});
  }

  const file = el("input", { type: "file", required: true, "aria-describedby": "memory-file-types" });
  const fileTypes = el("p", { class: "muted", id: "memory-file-types" });
  const [fileContext, fileContextField] = toggle("Allow use in model context", "לאפשר שימוש בהקשר למודל");
  const upload = submit("Ingest document", "קליטת מסמך");
  const uploadForm = el("form", { class: "form", onsubmit: busy(upload, async () => {
    const selectedFile = file.files[0];
    const contentBase64 = await fileBase64(selectedFile);
    const stored = await call("/ingest", "POST", {
      filename: selectedFile.name,
      content_base64: contentBase64,
      model_context: fileContext.checked,
    });
    if (!live()) return;
    file.value = "";
    fileContext.checked = false;
    activity.textContent = t("Document stored as an untrusted source.", "המסמך נשמר כמקור לא מהימן.");
    await load();
    if (stored.id && live()) await openItem(stored.id);
  }) },
    field(t("Document or project file", "מסמך או קובץ פרויקט"), file),
    fileTypes,
    fileContextField,
    actions(upload),
  );

  const [repoContext, repoContextField] = toggle("Allow use in model context", "לאפשר שימוש בהקשר למודל");
  const repoRefresh = button(t("Refresh repository index", "רענון אינדקס המאגר"), null);
  repoRefresh.onclick = busy(repoRefresh, async () => {
    const report = await call("/repository/refresh", "POST", { model_context: repoContext.checked });
    if (!live()) return;
    activity.textContent = t(
      `Repository indexed · ${report.added} added · ${report.updated} updated · ${report.unchanged} unchanged · ${report.stale} stale`,
      `אינדקס המאגר עודכן · ${report.added} נוספו · ${report.updated} עודכנו · ${report.unchanged} ללא שינוי · ${report.stale} לא עדכניים`,
    );
    await load();
  });
  const repository = el("div", { class: "form" }, repoContextField, actions(repoRefresh));
  const repoUnavailable = muted(
    "The execution broker is required for PDF, DOCX and repository indexing.",
    "קליטת PDF ו־DOCX ואינדוקס מאגר דורשים מתווך הרצה.",
  );
  const newMemory = el("div");
  function createForm() {
    newMemory.replaceChildren(editor({
      admin,
      save: async (body) => {
        const added = await call("", "POST", body);
        if (!live()) return;
        createForm();
        await load();
        if (live()) await openItem(added.id);
      },
    }));
  }
  createForm();

  function renderTools(capabilities) {
    repository.hidden = !capabilities.broker;
    repoUnavailable.hidden = Boolean(capabilities.broker);
    fileTypes.textContent = capabilities.broker
      ? t("Text, Markdown, PDF, DOCX, CSV and project files up to 192 KiB.",
          "טקסט, Markdown, ‏PDF, ‏DOCX, ‏CSV וקובצי פרויקט עד 192 KiB.")
      : t("Text, Markdown, CSV and project files up to 192 KiB.",
          "טקסט, Markdown, ‏CSV וקובצי פרויקט עד 192 KiB.");
  }
  tools.append(
    toolAction(t("New memory", "רשומת זיכרון חדשה"),
      panel(t("Record memory", "תיעוד בזיכרון"), newMemory)),
    toolAction(t("Import a source", "ייבוא מקור"),
      panel(t("Import and index", "קליטה ואינדוקס"), uploadForm, repoUnavailable, repository, activity)),
  );
  tools.hidden = true;

  const download = button(t("Export memory JSON", "ייצוא זיכרון כ־JSON"), null);
  const [includeRevisions, revisionsField] = toggle("Include revision history in export", "לכלול היסטוריית גרסאות בייצוא");
  download.onclick = busy(download, async () => {
    const bundle = { version: 1, project, items: [] };
    let cursor = 0;
    for (let pageIndex = 0; pageIndex < 160; pageIndex++) {
      const data = await call("/export?" + new URLSearchParams({
        limit: 25, offset: cursor, include_revisions: includeRevisions.checked,
      }));
      bundle.version = data.version;
      bundle.items.push(...data.items);
      if (!live()) return;
      if (data.next_offset == null) {
        const url = URL.createObjectURL(new Blob([JSON.stringify(bundle, null, 2)], { type: "application/json" }));
        el("a", { href: url, download: project + "-memory.json" }).click();
        setTimeout(() => URL.revokeObjectURL(url), 1000);
        return;
      }
      if (!Number.isInteger(data.next_offset) || data.next_offset <= cursor) break;
      cursor = data.next_offset;
    }
    throw Error(t("Memory export did not finish.", "ייצוא הזיכרון לא הושלם."));
  });
  const filtersForm = el("form", { class: "form", onsubmit: busy(search, async () => {
    filters = Object.fromEntries(Object.entries({
      q: query.value.trim(), category: category.value, trust: trust.value, status: status.value,
      rerank: rerank.checked ? "true" : null,
    }).filter(([, value]) => value));
    await load();
  }) },
    field(t("Search query", "שאילתת חיפוש"), query),
    toolOptions(t("Search filters", "מסנני חיפוש"),
      el("div", { class: "memory-filters" },
        field(t("Category filter", "סינון קטגוריה"), category),
        field(t("Trust filter", "סינון רמת אמון"), trust),
        field(t("Status filter", "סינון מצב"), status)),
      rerankField),
    actions(search),
  );
  const browser = panel(t("Project memory records", "רשומות זיכרון בפרויקט"),
    filtersForm, meta, list, actions(previous, next),
    el("div", { class: "form memory-export" }, revisionsField, actions(download)),
  );
  view.append(tools, el("div", { class: "cols memory-layout" }, browser, detail));
  filters = { status: status.value };
  list.append(muted("Loading project memory…", "זיכרון הפרויקט נטען…"));
  void safe(() => load())();
  return () => page.abort();
}
