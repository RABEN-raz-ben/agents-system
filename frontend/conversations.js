import { actions, button, el, field, panel } from "./dom.js";
import { api, apiResponse, badge, notify, safe, stateName, t } from "./app.js";
import { messageMemory } from "./message-memory.js";
import { availableModes, currentStage, executionPlan } from "./plan.js";
import { memorySources } from "./knowledge-memory.js";
import { projectInstructions, repositoryProgress, repositoryReview } from "./repository.js";
import { developmentEnvironment } from "./development.js";
import { managedApplication } from "./application.js";

const active = (run) => ["queued", "running"].includes(run?.status);
const route = (part) => encodeURIComponent(part);

async function readEvents(path, cursor, signal, receive) {
  const response = await apiResponse(
    `${path}/stream?after=${cursor}`,
    "GET",
    undefined,
    signal,
  );
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let pending = "";
  let data = [];
  try {
    while (!signal.aborted) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      let end;
      while ((end = pending.indexOf("\n")) !== -1) {
        const line = pending.slice(0, end).replace(/\r$/, "");
        pending = pending.slice(end + 1);
        if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        if (!line && data.length) {
          const event = JSON.parse(data.join("\n"));
          data = [];
          await receive(event);
        }
      }
    }
  } finally {
    await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}

const submitButton = (en, he) =>
  el("button", { type: "submit", class: "primary" }, t(en, he));
const empty = (en, he) => el("p", { class: "muted" }, t(en, he));

export function conversationsPage(
  view,
  { project, chooseProject, agents, saved, session },
) {
  if (session.role === "viewer") {
    view.append(
      empty(
        "Conversations require an operator or administrator key.",
        "לגישה לשיחות נדרש מפתח מפעיל או מנהל.",
      ),
    );
    return;
  }

  const page = new AbortController();
  const application = session.features?.application ? managedApplication(project, session.role === "admin", page.signal) : null;
  if (application) { application.hidden = true; view.append(application); }
  const environment = session.features?.development
    ? developmentEnvironment(project, session.role === "admin", page.signal) : null;
  if (environment) {
    environment.hidden = true;
    view.append(environment);
  }
  let turn, stream;
  const base = "projects/" + route(project) + "/conversations";
  const read = (path, signal = page.signal) =>
    api(path, "GET", undefined, signal);
  const projects = el("div", {});
  const list = el("div", { class: "conversation-list" });
  const thread = el("div", { class: "stack conversation-thread" });
  const side = el(
    "div",
    { class: "stack conversation-sidebar" },
    panel(t("Projects", "פרויקטים"), projects),
  );
  const layout = el("div", { class: "conversation-layout" }, side, thread);
  view.append(layout);
  let items = [];
  let beforeConversation = null;
  const moreConversations = button(
    t("More conversations", "שיחות נוספות"),
    safe(async () => {
      moreConversations.disabled = true;
      try {
        const next = await read(`${base}?before=${route(beforeConversation)}`);
        if (page.signal.aborted) return;
        items = [...items, ...next];
        beforeConversation = next.length === 100 ? next.at(-1).id : null;
        renderConversationList(saved.conversation);
      } finally {
        moreConversations.disabled = false;
      }
    }),
  );

  async function loadProjects() {
    let pageItems = await read("projects");
    if (page.signal.aborted) return;
    let selectedProject = pageItems.find((item) => item.id === project);
    if (!selectedProject && pageItems.length === 100) {
      try {
        selectedProject = await read("projects/" + route(project));
      } catch (error) {
        if (error.status !== 404) throw error;
      }
      if (page.signal.aborted) return;
    }
    const picker = el("select", {
      onchange: (event) => chooseProject(event.target.value),
    });
    let after = pageItems.length === 100 ? pageItems.at(-1).id : null;
    const moreProjects = button(
      t("More projects", "פרויקטים נוספים"),
      safe(async () => {
        moreProjects.disabled = true;
        try {
          const next = await read("projects?after=" + route(after));
          if (page.signal.aborted) return;
          pageItems = [...pageItems, ...next];
          after = next.length === 100 ? next.at(-1).id : null;
          renderProjectPicker();
        } finally {
          moreProjects.disabled = false;
        }
      }),
    );
    function renderProjectPicker() {
      const choices = new Map(pageItems.map((item) => [item.id, item]));
      if (selectedProject) choices.set(project, selectedProject);
      picker.replaceChildren(
        ...[...choices.values()].map((item) =>
          el("option", { value: item.id, dir: "auto" }, item.title),
        ),
      );
      if (!selectedProject)
        picker.prepend(
          el("option", { value: project, disabled: true }, project),
        );
      picker.value = project;
      moreProjects.hidden = after == null;
    }
    renderProjectPicker();
    const id = el("input", {
      required: true,
      maxlength: 48,
      dir: "ltr",
      pattern: "[a-zA-Z0-9][a-zA-Z0-9_\\-]{0,47}",
      value: selectedProject ? "" : project,
    });
    const title = el("input", { required: true, maxlength: 100, dir: "auto" });
    const submit = submitButton("Create project", "יצירת פרויקט");
    const create = el(
      "details",
      { class: "conversation-create", open: !selectedProject },
      el("summary", {}, t("New project", "פרויקט חדש")),
      el(
        "form",
        {
          class: "form",
          onsubmit: safe(async () => {
            submit.disabled = true;
            try {
              const created = await api("projects", "POST", {
                id: id.value,
                title: title.value.trim(),
              });
              if (page.signal.aborted) return;
              if (created.id === project) await loadProjects();
              else chooseProject(created.id);
            } finally {
              submit.disabled = false;
            }
          }),
        },
        field(t("Project ID", "מזהה פרויקט"), id),
        field(t("Project name", "שם הפרויקט"), title),
        submit,
      ),
    );
    projects.replaceChildren(
      field(t("Saved projects", "פרויקטים שמורים"), picker),
      actions(moreProjects),
      create,
    );
    if (environment) environment.hidden = !selectedProject;
    if (application) application.hidden = !selectedProject;
    if (selectedProject) await loadConversations();
    else
      thread.replaceChildren(
        empty(
          "Save this project to start a conversation.",
          "יש לשמור את הפרויקט כדי להתחיל שיחה.",
        ),
      );
  }

  async function loadConversations(wanted = saved.conversation) {
    const pageItems = await read(base);
    if (page.signal.aborted) return;
    items = pageItems;
    beforeConversation = items.length === 100 ? items.at(-1).id : null;
    const id =
      items.find((item) => item.id === wanted)?.id ??
      saved.conversationRecord?.id ??
      items[0]?.id;
    if (!side.contains(list)) {
      const name = el("input", { required: true, maxlength: 100, dir: "auto" });
      const submit = submitButton("Create conversation", "יצירת שיחה");
      side.append(
        panel(
          t("Conversation list", "רשימת שיחות"),
          list,
          actions(moreConversations),
          el(
            "form",
            {
              class: "form conversation-create",
              onsubmit: safe(async () => {
                submit.disabled = true;
                try {
                  const result = await api(base, "POST", {
                    title: name.value.trim(),
                  });
                  if (page.signal.aborted) return;
                  name.value = "";
                  await loadConversations(result.id);
                } finally {
                  submit.disabled = false;
                }
              }),
            },
            field(t("Conversation name", "שם השיחה"), name),
            submit,
          ),
        ),
      );
    }
    renderConversationList(id);
    if (id) await showConversation(id);
    else
      thread.replaceChildren(
        empty("Create a conversation to begin.", "צרו שיחה כדי להתחיל."),
      );
  }

  function renderConversationList(id) {
    const choices = new Map(items.map((item) => [item.id, item]));
    if (
      saved.conversationRecord &&
      saved.conversationRecord.id === id &&
      !choices.has(id)
    )
      choices.set(id, saved.conversationRecord);
    list.replaceChildren(
      ...[...choices.values()].map((item) =>
        el(
          "button",
          {
            type: "button",
            class: "item",
            "aria-pressed": item.id === id,
            "data-conversation": item.id,
            onclick: safe(() => showConversation(item.id)),
          },
          el("span", { dir: "auto" }, item.title),
        ),
      ),
    );
    moreConversations.hidden = beforeConversation == null;
  }

  async function showConversation(id) {
    turn?.abort();
    stream?.abort();
    const request = new AbortController();
    turn = request;
    const visible = () => !page.signal.aborted && !request.signal.aborted;
    const url = base + "/" + route(id);
    saved.conversation = id;
    saved.drafts ??= new Map();
    for (const item of list.children)
      item.setAttribute(
        "aria-pressed",
        String(item.dataset.conversation === id),
      );
    thread.replaceChildren(empty("Loading conversation…", "השיחה נטענת…"));

    let conversation = await read(url, request.signal);
    if (!visible()) return;
    saved.conversationRecord = { id, title: conversation.title };
    let selectedRun = null;
    let runRecord = null;
    let pending = false;
    let conversationRequest = 0;
    let before = conversation.next_cursor;
    let olderMessages = [];
    let olderRuns = [];
    const messages = el("ol", {
      class: "transcript",
      "aria-label": t("Messages", "הודעות"),
    });
    const older = button(
      t("Older messages", "הודעות קודמות"),
      safe(async () => {
        older.disabled = true;
        try {
          const history = await read(`${url}?before=${before}`, request.signal);
          if (!visible()) return;
          olderMessages = [...history.messages, ...olderMessages];
          olderRuns = [...history.runs, ...olderRuns];
          before = history.next_cursor;
          renderConversation();
        } finally {
          older.disabled = false;
        }
      }),
    );
    const transcript = panel(conversation.title, actions(older), messages);
    transcript.querySelector("h2").dir = "auto";
    const draft = el("textarea", {
      maxlength: 4000,
      required: true,
      dir: "auto",
      placeholder: t(
        "Ask a question or describe the work",
        "אפשר לשאול שאלה או לתאר משימה",
      ),
    });
    const recoveredGoal = saved.goalSeed?.id === id && !conversation.messages.length ? saved.goalSeed : null;
    if (saved.goalSeed?.id === id) delete saved.goalSeed;
    if (recoveredGoal && !saved.drafts.has(id)) saved.drafts.set(id, recoveredGoal.prompt);
    draft.value = saved.drafts.get(id) ?? "";
    draft.addEventListener("input", () => saved.drafts.set(id, draft.value));
    const mode = el(
      "select",
      {},
      availableModes(session.features)
        .map(([value, label]) => el("option", { value }, label)),
    );
    if (recoveredGoal) mode.value = recoveredGoal.mode;
    const paths = el("textarea", { dir: "ltr", rows: 2 });
    const repositoryOptions = el("div", { class: "stack", hidden: true },
      field(t("Permitted paths (optional, one per line)", "נתיבים מותרים (אופציונלי, נתיב בכל שורה)"), paths),
      el("small", { class: "muted" }, t(
        "Leave blank to use eligible existing modules. List up to 24 exact paths to restrict edits or permit a new file.",
        "אפשר להשאיר ריק כדי להשתמש במודולים המותרים הקיימים. ניתן לציין עד 24 נתיבים מדויקים להגבלת עריכות או להוספת קובץ.",
      )), projectInstructions(project, request.signal));
    repositoryOptions.hidden = mode.value !== "repository";
    mode.addEventListener("change", () => { repositoryOptions.hidden = mode.value !== "repository"; });
    const send = submitButton("Send message", "שליחת הודעה");
    const runPicker = el("select", {
      onchange: safe(() => openRun(runPicker.value)),
    });
    const pickerField = field(t("Run", "הרצה"), runPicker);
    const progress = el("div", { class: "run-status row", role: "status" });
    const stop = button(
      t("Stop run", "עצירת הרצה"),
      safe(() => action("cancel")),
      "danger",
    );
    const resume = button(
      t("Resume run", "המשך הרצה"),
      safe(() => action("resume")),
    );
    const controls = el("div", { class: "actions run-controls" }, stop, resume);
    const plan = el("div", { class: "run-plan" });
    const candidatePanel = el("div", {});
    const runPanel = panel(
      t("Execution plan", "תוכנית ביצוע"),
      pickerField,
      progress,
      controls,
      plan,
      candidatePanel,
    );
    const streamIssue = el("div", { role: "status" });
    runPanel.append(streamIssue);

    function renderConversation() {
      const allMessages = new Map(
        [...olderMessages, ...conversation.messages].map((message) => [
          message.id,
          message,
        ]),
      );
      const allRuns = new Map(
        [...olderRuns, ...conversation.runs].map((run) => [run.id, run]),
      );
      const rendered = [...allMessages.values()].map((message) =>
        el(
          "li",
          {
            class:
              "message " +
              (message.role === "assistant"
                ? "assistant-message"
                : "user-message"),
          },
          el(
            "strong",
            {},
            message.role === "assistant" ? "Relay" : t("You", "אתם"),
          ),
          el("div", { class: "message-text", dir: "auto" }, message.content),
          session.features?.conversation_memory ? messageMemory(project, id, message, request.signal) : null,
        ),
      );
      messages.replaceChildren(...rendered);
      older.hidden = before == null;
      if (!rendered.length)
        messages.append(
          el(
            "li",
            { class: "muted" },
            t("No messages yet.", "עדיין אין הודעות."),
          ),
        );
      runPicker.replaceChildren(
        ...[...allRuns.values()].reverse().map((run, n) =>
          el(
            "option",
            {
              value: run.id,
            },
            `${allRuns.size - n} · ${stateName(run.id === runRecord?.id ? runRecord.status : run.status)}`,
          ),
        ),
      );
      if (selectedRun) runPicker.value = selectedRun;
      runPanel.hidden = !conversation.runs.length;
    }

    function updateControls() {
      const latest = conversation.runs.at(-1);
      const busy = active(runRecord?.id === latest?.id ? runRecord : latest);
      send.disabled = pending || busy;
      mode.disabled = pending || busy;
      runPicker.disabled = busy || pending;
      stop.hidden = !active(runRecord);
      resume.hidden = !runRecord?.resumable || busy;
      stop.disabled = pending;
      resume.disabled = pending;
    }

    async function refreshConversation(signal = request.signal) {
      const ticket = ++conversationRequest;
      const updated = await read(url, signal);
      if (!visible() || signal.aborted || ticket !== conversationRequest)
        return;
      const firstMessage = updated.messages[0]?.id;
      const uncovered = conversation.messages.filter(
        (message) => message.id < firstMessage,
      );
      if (uncovered.length) {
        olderMessages.push(...uncovered);
        const uncoveredRuns = new Set(
          uncovered.map((message) => message.run_id),
        );
        olderRuns.push(
          ...conversation.runs.filter((run) => uncoveredRuns.has(run.id)),
        );
      }
      conversation = updated;
      renderConversation();
      updateControls();
    }

    async function action(name) {
      const runId = selectedRun;
      if (pending || !runId) return;
      pending = true;
      updateControls();
      try {
        const result = await api(`${url}/runs/${route(runId)}/${name}`, "POST");
        if (!visible()) return;
        await refreshConversation();
        if (visible() && selectedRun === runId) await openRun(runId, result);
      } finally {
        pending = false;
        if (visible()) updateControls();
      }
    }

    const composer = el(
      "form",
      {
        class: "form conversation-composer",
        onsubmit: safe(async () => {
          const prompt = draft.value;
          if (pending || send.disabled || !prompt.trim()) return;
          const editablePaths = paths.value.split("\n").map((path) => path.trim()).filter(Boolean);
          if (mode.value === "repository" && editablePaths.length > 24)
            throw Error(t("Choose up to 24 paths.", "אפשר לבחור עד 24 נתיבים."));
          pending = true;
          updateControls();
          try {
            const result = await api(url + "/messages", "POST", {
              prompt,
              mode: mode.value,
              ...(mode.value === "repository" && editablePaths.length ? { editable_paths: editablePaths } : {}),
            });
            if (saved.drafts.get(id) === prompt) saved.drafts.delete(id);
            if (!visible()) return;
            if (draft.value === prompt) draft.value = "";
            await refreshConversation();
            if (visible()) await openRun(result.id, result);
          } finally {
            pending = false;
            if (visible()) updateControls();
          }
        }),
      },
      field(t("Message Relay", "הודעה ל־Relay"), draft),
      actions(field(t("Execution mode", "מצב ביצוע"), mode), send),
      session.features?.repository ? repositoryOptions : null,
    );
    transcript.append(composer);
    thread.replaceChildren(transcript, runPanel);
    renderConversation();
    updateControls();
    if (conversation.runs.length) await openRun(conversation.runs.at(-1).id);

    async function openRun(runId, knownRun) {
      stream?.abort();
      const connection = new AbortController();
      stream = connection;
      const attached = () => visible() && !connection.signal.aborted;
      const path = url + "/runs/" + route(runId);
      selectedRun = runId;
      runPicker.value = runId;
      runRecord = knownRun ?? null;
      progress.replaceChildren(empty("Loading run…", "ההרצה נטענת…"));
      plan.replaceChildren();
      candidatePanel.replaceChildren();
      let reviewKey = null;
      streamIssue.replaceChildren();
      updateControls();
      const events = [];
      let cursor = 0;
      let initial = true;

      function renderRun() {
        const stage = active(runRecord) ? currentStage(events) : null;
        const summary = [runRecord.status, stage].join("|");
        if (
          progress.dataset.summary !== summary ||
          !progress.querySelector(".badge")
        ) {
          progress.dataset.summary = summary;
          progress.replaceChildren(badge(runRecord.status));
          if (stage) progress.append(el("span", {}, stage));
        }
        const evidenceOpen = plan.querySelector(".plan-evidence")?.open;
        const memoryOpen = plan.querySelector(".memory-sources")?.open;
        const receiptsOpen = plan.querySelector("[data-repository-receipts]")?.open;
        const sources = memorySources(runRecord.result?.memory);
        if (sources) sources.open = memoryOpen ?? false;
        plan.replaceChildren(
          executionPlan(runRecord, events, agents, evidenceOpen),
        );
        if (runRecord.mode === "repository" || runRecord.strategy === "repository") {
          const details = repositoryProgress(runRecord, events);
          if (details) {
            const receipts = details.querySelector("[data-repository-receipts]");
            if (receipts) receipts.open = receiptsOpen ?? false;
            plan.append(details);
          }
          const candidate = runRecord.result?.repository?.adoption;
          if (candidate?.candidate_id && reviewKey !== candidate.candidate_id && runRecord.status === "completed") {
            reviewKey = candidate.candidate_id;
            candidatePanel.replaceChildren(repositoryReview(project, candidate, session.role === "admin", connection.signal));
          }
        }
        const olderContext = runRecord.result?.compacted?.excerpts;
        if (olderContext > 0) plan.append(empty(
          `Earlier conversation excerpts carried forward · ${olderContext}`,
          `קטעים מוקדמים מהשיחה שנכללו בהקשר · ${olderContext}`,
        ));
        if (sources) plan.append(sources);
        const skill = runRecord.result?.skill;
        if (skill) plan.append(el("section",{class:"plan-criteria"},el("h3",{},t("Skill execution","ביצוע מיומנות")),
          el("p",{dir:"auto"},skill.slug," · ",t("Version","גרסה")," ",String(skill.version)," · ",
            skill.scope === "global" ? t("Global","כללי") : project),
          el("p",{},t("Model calls","קריאות למודל")," · ",String(runRecord.result.execution.model_calls)),
          el("p",{class:"code break",dir:"ltr"},skill.receipt_id),
          el("details",{},el("summary",{},t("Step results","תוצאות השלבים")),
            el("pre",{class:"report",dir:"auto"},JSON.stringify(skill.steps,null,2)))));
        const candidate = runRecord.result?.application;
        if (candidate) {
          plan.append(el("section",{class:"plan-criteria"},el("h3",{},t("Application candidate","הצעת יישום")),
            el("p",{class:"code break",dir:"ltr"},candidate.candidate_revision),
            el("p",{},t("Declared cases passed","בדיקות מוצהרות שעברו")," · ",String(candidate.tests.passed),"/",String(candidate.tests.total)),
            el("p",{class:"muted"},runRecord.result.simulated
              ? t("Design source: simulated model","מקור התכנון: מודל מדומה")
              : t("Design source: local model","מקור התכנון: מודל מקומי"))));
        }
        if (runRecord.error?.message)
          plan.prepend(
            el(
              "p",
              { class: "run-error", dir: "auto" },
              runRecord.error.message,
            ),
          );
        updateControls();
      }

      async function watch() {
        let failures = 0;
        while (attached()) {
          try {
            if (initial) {
              const fetched = knownRun ?? (await read(path, connection.signal));
              if (!attached()) return;
              runRecord = fetched;
              renderRun();
              initial = false;
            }
            await readEvents(path, cursor, connection.signal, async (event) => {
              if (!attached() || event.id <= cursor) return;
              if (event.kind === "run.planned" && !runRecord.plan) {
                const planned = await read(path, connection.signal);
                if (!attached()) return;
                runRecord = planned;
              }
              cursor = event.id;
              events.push(event);
              if (
                event.kind === "run.status" &&
                active(runRecord) &&
                event.detail.status === "running"
              )
                runRecord.status = "running";
              renderRun();
            });
            if (!attached()) return;
            const fetched = await read(path, connection.signal);
            if (!attached()) return;
            runRecord = fetched;
            streamIssue.replaceChildren();
            renderRun();
            if (!active(runRecord)) {
              await refreshConversation(connection.signal);
              return;
            }
            failures = 0;
          } catch (error) {
            if (!attached()) return;
            if (++failures >= 3) {
              streamIssue.replaceChildren(
                empty(
                  "Live updates disconnected.",
                  "החיבור לעדכונים חיים נותק.",
                ),
                button(t("Reconnect updates", "חיבור מחדש לעדכונים"), () => {
                  streamIssue.replaceChildren();
                  void watch();
                }),
              );
              notify(error.message);
              return;
            }
          }
          await new Promise((resolve) => setTimeout(resolve, 850));
        }
      }
      void watch();
    }
  }

  projects.append(empty("Loading projects…", "הפרויקטים נטענים…"));
  safe(loadProjects)();
  return () => {
    page.abort();
    turn?.abort();
    stream?.abort();
  };
}
