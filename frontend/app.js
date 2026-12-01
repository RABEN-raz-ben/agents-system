import { el, field, panel, actions, button, facts } from "./dom.js";
import { executionTree } from "./activity.js";
import { recipesPage } from "./recipes.js";
import { knowledgePage, operationsPage } from "./resources.js";
import { conversationsPage } from "./conversations.js";
import { integrationsPage } from "./integrations.js";
import { researchPage } from "./research.js";
import { automationsPage } from "./automations.js";
import { laboratoryPage } from "./laboratory.js";
import { skillsPage } from "./skills.js";
import { projectTools } from "./project-tools.js";
import { workspacePage } from "./workspace.js";

let language = localStorage.getItem("relay-language") || "he";
let token = "",
  session,
  agents = [],
  page = "tasks",
  project = "default",
  selected = null,
  timer,
  generation = 0,
  noticeTimer,
  disposePage;
const conversationState = new Map();
const goalDrafts = new Map();
let sectionTarget;
const main = document.querySelector("#app");
export const t = (en, he) => (language === "he" ? he : en);
const pages = () => ({
  ...(session.features?.workspace && {
    workspace: t("Workspace", "סביבת עבודה"),
  }),
  ...(session.role !== "viewer" && (session.features?.engineering || session.features?.application) && { tools: t("Project tools", "כלי הפרויקט") }),
  tasks: t("Task desk", "שולחן המשימות"),
  ...(session.features?.conversations && {
    conversations: t("Conversations", "שיחות"),
  }),
  agents: t("Agents", "סוכנים"),
  ...(session.features?.skills && { skills:t("Skills","מיומנויות") }),
  knowledge: t("Knowledge", "מאגר הידע"),
  recipes: t("Automations", "אוטומציות"),
  ...(session.features?.automations && {
    automations: t("Scheduled workflows", "תהליכים מתוזמנים"),
  }),
  ...(session.features?.integrations && {
    integrations: t("Integrations", "אינטגרציות"),
    research: t("Research", "מחקר"),
  }),
  ...(session.role === "admin" && session.features?.lab_dashboard && { laboratory:t("Laboratory","מעבדה") }),
  operations: t("Operations", "תפעול"),
});
const navSymbols = {
  workspace: "⌂",
  tools: "⌗",
  tasks: "▦",
  conversations: "▱",
  agents: "◇",
  skills: "⌘",
  knowledge: "▤",
  recipes: "↻",
  automations: "◷",
  integrations: "⊞",
  research: "⌕",
  laboratory: "◈",
  operations: "≋",
};
export function notify(message) {
  document.querySelector("#notice").textContent = message;
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(
    () => (document.querySelector("#notice").textContent = ""),
    6500,
  );
}
export async function apiResponse(path, method = "GET", body, signal) {
  const activeToken = token;
  const response = await fetch("/api/" + path, {
    method,
    headers: {
      Authorization: "Bearer " + activeToken,
      ...(body ? { "Content-Type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    signal,
  });
  if (!response.ok) {
    if (response.status === 401 && token === activeToken && session) logout();
    const data = await response.json().catch(() => null);
    const error = new Error(data?.detail || String(response.status));
    error.status = response.status;
    throw error;
  }
  return response;
}
export async function api(path, method = "GET", body, signal) {
  const response = await apiResponse(path, method, body, signal);
  return response.status === 204 ? null : response.json();
}
export const safe = (fn) => async (event) => {
  event?.preventDefault();
  try {
    await fn(event);
  } catch (error) {
    if (error.name !== "AbortError") notify(error.message);
  }
};
function langButton() {
  return button(
    t("עברית", "English"),
    () => {
      language = language === "he" ? "en" : "he";
      localStorage.setItem("relay-language", language);
      render();
    },
    "lang",
  );
}
function brand() {
  return el(
    "div",
    { class: "brand", lang: "en" },
    el("i", { class: "mark", "aria-hidden": "true" }),
    "Relay",
  );
}
function logout() {
  token = "";
  session = null;
  selected = null;
  agents = [];
  conversationState.clear();
  goalDrafts.clear();
  sectionTarget = null;
  project = "default";
  page = "tasks";
  render();
}
function login() {
  const key = el("input", {
    type: "password",
    required: true,
    autocomplete: "off",
    spellcheck: "false",
    id: "access-key",
  });
  const submit = el(
    "button",
    { class: "primary", type: "submit" },
    t("Open workbench", "כניסה לסביבת העבודה"),
  );
  const form = el(
    "form",
    {
      class: "form",
      onsubmit: safe(async () => {
        submit.disabled = true;
        token = key.value.trim();
        try {
          const info = await api("session");
          agents = await api("agents");
          session = info;
          page = session.features?.workspace ? "workspace" : "tasks";
          key.value = "";
          render();
        } catch (e) {
          token = "";
          throw e;
        } finally {
          submit.disabled = false;
        }
      }),
    },
    field(t("Access key", "מפתח גישה"), key),
    submit,
  );
  return el(
    "main",
    { class: "login" },
    el(
      "section",
      { class: "splash" },
      brand(),
      el(
        "div",
        {},
        el(
          "h1",
          {},
          t("Your private AI workbench", "סביבת העבודה הפרטית שלך ל־AI"),
        ),
        el(
          "div",
          { class: "flow", "aria-hidden": "true" },
          "Manager",
          el("i"),
          "Agents",
          el("i"),
          "Memory",
        ),
      ),
    ),
    el(
      "section",
      { class: "entry" },
      langButton(),
      el("h2", {}, t("Connect to Relay", "כניסה ל־Relay")),
      el(
        "p",
        { class: "muted" },
        t(
          "Use a role key from the .env file on your server.",
          "מפתח הגישה נמצא בקובץ ‎.env בשרת שלך. ההרשאות נקבעות לפי המפתח.",
        ),
      ),
      form,
    ),
  );
}
function choose(next, target, goalSeed) {
  if (next === "tasks" && target) selected = target;
  if (next === "conversations" && target) {
    const saved = conversationState.get(project) || {};
    if (saved.conversationRecord?.id !== target) delete saved.conversationRecord;
    saved.conversation = target;
    if (goalSeed) saved.goalSeed = goalSeed;
    conversationState.set(project, saved);
  }
  page = next;
  sectionTarget = (next === "operations" || next === "tools") ? target : null;
  render();
  document.getElementById("workspace-content")?.focus({ preventScroll: true });
}
function chooseProject(next) {
  if (next === project) return;
  project = next;
  selected = null;
  render();
  document.getElementById("workspace-content")?.focus({ preventScroll: true });
}
function render() {
  disposePage?.();
  disposePage = null;
  clearTimeout(timer);
  generation++;
  document.documentElement.lang = language;
  document.documentElement.dir = language === "he" ? "rtl" : "ltr";
  if (!session) {
    main.replaceChildren(login());
    return;
  }
  const titles = pages(),
    view = el("main", { class: "content", id: "workspace-content", tabindex: -1 });
  const workspace = el("input", {
    value: project,
    required: true,
    pattern: "[a-zA-Z0-9][a-zA-Z0-9_\\-]{0,47}",
    dir: "ltr",
    "aria-label": t("Project", "פרויקט"),
  });
  const changeProject = () => {
    if (workspace.reportValidity()) chooseProject(workspace.value);
  };
  workspace.addEventListener("change", changeProject);
  const nav = el(
    "nav",
    { class: "nav", "aria-label": t("Sections", "אזורים") },
    Object.entries(titles).map(([k, v]) =>
      el(
        "button",
        {
          type: "button",
          "aria-current": k === page ? "page" : null,
          onclick: () => choose(k),
        },
        el(
          "span",
          { class: "nav-symbol", "aria-hidden": "true" },
          navSymbols[k],
        ),
        v,
      ),
    ),
  );
  main.replaceChildren(
    el("a", { class: "skip-link", href: "#workspace-content" }, t("Skip to content", "דילוג לתוכן")),
    el(
      "div",
      { class: "shell" },
      el(
        "aside",
        {},
        brand(),
        nav,
        el(
          "div",
          { class: "rail-foot" },
          el(
            "span",
            { class: "role" },
            t("Access", "הרשאה") + " · " + session.role,
          ),
          button(t("Sign out", "יציאה"), logout),
        ),
      ),
      el(
        "div",
        { class: "stage" },
        el(
          "header",
          { class: "top" },
          el("label", { class: "project" }, t("Project", "פרויקט"), workspace),
          langButton(),
        ),
        view,
      ),
    ),
  );
  view.append(el("h1", { class: "title" }, titles[page]));
  const state = { session, agents, project, redraw: render, sectionTarget };
  const openConversations = titles.conversations ? () => choose("conversations") : null;
  if (page === "workspace") {
    if (!goalDrafts.has(project)) goalDrafts.set(project, {});
    disposePage = workspacePage(view, { ...state, choose, chooseProject, draft: goalDrafts.get(project) });
  }
  if (page === "tools") disposePage = projectTools(view, state);
  if (page === "tasks") taskPage(view);
  if (page === "conversations") {
    if (!conversationState.has(project)) conversationState.set(project, {});
    disposePage = conversationsPage(view, {
      ...state,
      chooseProject,
      saved: conversationState.get(project),
    });
  }
  if (page === "agents")
    view.append(
      el(
        "div",
        { class: "cards" },
        agents.map((a) =>
          panel(
            a.label,
            el("p", { dir: "auto" }, a.role),
            facts([
              [t("Model route", "נתיב מודל"), a.model],
              [t("Tools", "כלים"), a.tools.join(", ") || "—"],
              [t("Delegates", "האצלה"), a.delegates.join(", ") || "—"],
              [t("Output limit", "מגבלת פלט"), a.limits.max_output_tokens],
            ]),
          ),
        ),
      ),
    );
  if (page === "laboratory") disposePage = laboratoryPage(view);
  if (page === "skills") disposePage = skillsPage(view,state);
  if (page === "knowledge") disposePage = knowledgePage(view, state);
  if (page === "recipes") safe(() => recipesPage(view, state))();
  if (page === "automations") disposePage = automationsPage(view, {
    ...state,
    openIntegrations: titles.integrations ? () => choose("integrations") : null,
  });
  if (page === "integrations") disposePage = integrationsPage(view, { ...state, openConversations });
  if (page === "research") disposePage = researchPage(view, { ...state, openConversations });
  if (page === "operations") safe(() => operationsPage(view, state))();
}
export const stateName = (s) =>
  language === "en"
    ? s
    : {
        queued: "בתור",
        running: "בביצוע",
        completed: "הושלמה",
        cancelled: "בוטלה",
        interrupted: "נקטעה",
        failed: "נכשלה",
      }[s] || s;
export const badge = (s) => el("span", { class: "badge " + s }, stateName(s));
function taskPage(view) {
  const historyBase = "projects/" + encodeURIComponent(project) + "/history";
  const cursors = [null];
  const detail = el("div", {}),
    history = el("div", {}),
    currentGeneration = generation;
  const refreshBtn = button(
    t("Refresh", "רענון"),
    safe(() => refresh()),
  );
  const left = el("div", { class: "stack" }),
    right = el(
      "div",
      { class: "stack" },
      panel(t("Recent tasks", "משימות אחרונות"), history, refreshBtn),
    );
  if (session.role !== "viewer") {
    const prompt = el("textarea", {
      id: "task-prompt",
      "aria-label": t("Task message", "תוכן המשימה"),
      required: true,
      maxlength: 4000,
      dir: "auto",
      placeholder: t("What should the team work on?", "על מה הצוות יעבוד?"),
    });
    const submit = el(
      "button",
      { class: "primary", type: "submit" },
      t("Run task", "הפעלת משימה"),
    );
    const worker = el(
      "select",
      { "aria-label": t("Worker assignment", "בחירת סוכן") },
      el("option", { value: "" }, t("Automatic assignment", "בחירה אוטומטית")),
      agents
        .filter((a) => a.id !== "manager")
        .map((a) => el("option", { value: a.id }, a.label)),
    );
    left.append(
      el(
        "section",
        { class: "panel hero" },
        el("h2", {}, t("Message the manager", "הודעה לסוכן המנהל")),
        el(
          "form",
          {
            class: "form",
            onsubmit: safe(async () => {
              submit.disabled = true;
              try {
                const job = await api("tasks", "POST", {
                  project,
                  prompt: prompt.value,
                  ...(worker.value ? { workers: [worker.value] } : {}),
                });
                if (currentGeneration !== generation) return;
                cursors.splice(1);
                selected = job.id;
                prompt.value = "";
                await refresh();
              } finally {
                submit.disabled = false;
              }
            }),
          },
          prompt,
          el("div", { class: "row" }, worker, submit),
        ),
      ),
    );
  }
  left.append(detail);
  const provider = session.models.provider;
  right.append(
    panel(
      t("Inference", "הסקת מודל"),
      facts([
        [t("Provider", "ספק"), provider],
        [t("Model", "מודל"), session.models.models[provider]],
        [t("Concurrent tasks", "משימות במקביל"), session.limits.max_active],
      ]),
      provider === "mock"
        ? el(
            "p",
            { class: "muted" },
            t(
              "Mock produces simulated reports for workflow testing.",
              "ספק Mock מחזיר דוחות מדומים לבדיקת תהליך העבודה.",
            ),
          )
        : null,
    ),
  );
  view.append(el("div", { class: "cols" }, left, right));
  let ticket = 0,
    displayedTerminalId = null;
  async function refresh() {
    if (currentGeneration !== generation) return;
    clearTimeout(timer);
    const request = ++ticket,
      valid = () => currentGeneration === generation && request === ticket;
    const cursor = cursors.at(-1);
    const { items: jobs, next_cursor: nextCursor } = await api(
      historyBase +
        "?limit=25" +
        (cursor ? "&before=" + encodeURIComponent(cursor) : ""),
    );
    if (!valid()) return;
    if (!jobs.some((job) => job.id === selected))
      selected = jobs[0]?.id ?? null;
    history.replaceChildren(
      ...jobs.map((j) =>
        el(
          "button",
          {
            class: "item",
            "aria-pressed": j.id === selected,
            onclick: safe(async () => {
              selected = j.id;
              await refresh();
            }),
          },
          el("span", { class: "crop", dir: "auto" }, j.prompt),
          el(
            "span",
            { class: "row" },
            badge(j.status),
            el(
              "small",
              { class: "time" },
              new Date(j.created_at).toLocaleTimeString(language, {
                hour: "2-digit",
                minute: "2-digit",
              }),
            ),
          ),
        ),
      ),
    );
    function navigateHistory(newer) {
      if (newer) cursors.pop();
      else cursors.push(nextCursor);
      selected = null;
      return refresh();
    }
    if (cursors.length > 1 || nextCursor)
      history.append(
        actions(
          cursors.length > 1
            ? button(
                t("Newer tasks", "משימות חדשות יותר"),
                safe(() => navigateHistory(true)),
              )
            : null,
          nextCursor
            ? button(
                t("Older tasks", "משימות ישנות יותר"),
                safe(() => navigateHistory(false)),
              )
            : null,
        ),
      );
    if (!jobs.length)
      history.append(
        el(
          "p",
          { class: "muted" },
          t("No tasks in this project yet.", "עדיין אין משימות בפרויקט הזה."),
        ),
      );
    if (selected && selected !== displayedTerminalId) {
      const [j, events] = await Promise.all([
        api("tasks/" + selected),
        api("tasks/" + selected + "/events"),
      ]);
      if (!valid()) return;
      const inner = panel(
        t("Task activity", "פעילות המשימה"),
        el(
          "div",
          { class: "row" },
          badge(j.status),
          el("small", { class: "time" }, j.id.slice(0, 10)),
        ),
        el("p", { dir: "auto" }, j.prompt),
        executionTree(events, agents, t, j.status),
        j.error ? el("p", { role: "alert" }, j.error) : null,
        j.result
          ? el(
              "details",
              {
                open: !events.some(
                  (e) =>
                    e.kind === "model.call" && e.detail.provider === "mock",
                ),
              },
              el("summary", {}, t("Consolidated report", "הדוח המאוחד")),
              el("pre", { class: "report", dir: "auto" }, j.result),
            )
          : null,
        j.usage?.calls
          ? facts([
              [t("Model calls", "קריאות למודל"), j.usage.calls],
              [t("Tokens", "טוקנים"), j.usage.total_tokens],
              [t("Cost (USD)", "עלות בדולר"), j.usage.cost_usd],
            ])
          : null,
      );
      if (["queued", "running"].includes(j.status) && session.role !== "viewer")
        inner.append(
          button(
            t("Cancel task", "ביטול משימה"),
            safe(async () => {
              await api("tasks/" + j.id + "/cancel", "POST");
              await refresh();
            }),
            "danger",
          ),
        );
      const timeline = el(
        "ol",
        { class: "events" },
        events.map((e) =>
          el(
            "li",
            {},
            el("span", { class: "code" }, e.kind),
            " · ",
            e.detail.agent ||
              stateName(e.detail.status) ||
              e.detail.previous_task ||
              "",
            e.detail.depth !== undefined
              ? " · " + t("depth ", "עומק ") + e.detail.depth
              : "",
          ),
        ),
      );
      inner.append(
        el(
          "details",
          { open: ["queued", "running"].includes(j.status) },
          el(
            "summary",
            {},
            t("Execution log", "יומן הרצה") + " (" + events.length + ")",
          ),
          timeline,
        ),
      );
      if (j.status === "completed" && session.role !== "viewer") {
        const msg = el("input", {
          required: true,
          maxlength: 1800,
          dir: "auto",
        });
        const sendFollowup = el(
          "button",
          {},
          t("Send follow-up", "שליחת שאלת המשך"),
        );
        inner.append(
          el(
            "form",
            {
              class: "form",
              onsubmit: safe(async () => {
                sendFollowup.disabled = true;
                try {
                  const created = await api(
                    "tasks/" + j.id + "/followup",
                    "POST",
                    { prompt: msg.value },
                  );
                  if (currentGeneration !== generation) return;
                  cursors.splice(1);
                  selected = created.id;
                  await refresh();
                } finally {
                  sendFollowup.disabled = false;
                }
              }),
            },
            field(t("Follow up on this result", "שאלת המשך על התוצאה"), msg),
            sendFollowup,
          ),
        );
      }
      if (session.role !== "viewer") {
        const url = historyBase + "/" + j.id;
        const exportJob = button(
          t("Export task", "ייצוא המשימה"),
          safe(async () => {
            const content = await api(url + "/export");
            const blob = URL.createObjectURL(
              new Blob([JSON.stringify(content, null, 2)], {
                type: "application/json",
              }),
            );
            el("a", { href: blob, download: "task-" + j.id + ".json" }).click();
            setTimeout(() => URL.revokeObjectURL(blob), 1000);
          }),
        );
        const erase =
          session.role === "admin" && !["running", "queued"].includes(j.status)
            ? button(
                t("Delete task", "מחיקת משימה"),
                safe(async () => {
                  if (
                    !confirm(
                      t(
                        "Permanently delete this task and its events?",
                        "למחוק לצמיתות את המשימה ואת יומן האירועים שלה?",
                      ) +
                        "\n" +
                        j.prompt.slice(0, 160),
                    )
                  )
                    return;
                  await api(url + "/delete", "POST", { confirm_id: j.id });
                  if (currentGeneration !== generation) return;
                  selected = null;
                  await refresh();
                }),
                "danger",
              )
            : null;
        inner.append(
          el(
            "details",
            {},
            el("summary", {}, t("Manage history", "ניהול היסטוריה")),
            actions(exportJob, erase),
          ),
        );
      }
      // Cache only when the history read already saw this terminal state. A task
      // can finish between the history, detail and event requests.
      const listed = jobs.find((job) => job.id === j.id);
      displayedTerminalId =
        listed?.status === j.status && !["running", "queued"].includes(j.status)
          ? j.id
          : null;
      detail.replaceChildren(inner);
    } else if (!selected) {
      displayedTerminalId = null;
      detail.replaceChildren();
    }
    if (valid() && jobs.some((j) => ["running", "queued"].includes(j.status)))
      timer = setTimeout(() => safe(refresh)(), 950);
  }
  safe(refresh)();
}
render();
