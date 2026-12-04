import { reportError, reportFailedRun, requestContext, responseDiagnostics } from "./error-report.js";
import { messageMemory } from "./message-memory.js";
import { depthLabel, depthSlider } from "./strength.js";
import { actions, button, el, field } from "./dom.js";
import { api, apiResponse, badge, notify, safe, t } from "./app.js";
import { availableModes, currentStage, executionPlan, verificationSummary } from "./plan.js";
import { memorySources } from "./knowledge-memory.js";
import { projectInstructions, repositoryProgress, repositoryReview } from "./repository.js";
import { developmentEnvironment } from "./development.js";
import { managedApplication } from "./application.js";
import { copyText, renderAnswer } from "./message-format.js";
import { renderChatAnswer } from "./chat-sources.js";
import { historyEntries } from "./chat-history.js";
import { quotedPassage, replyCards, selectionReply } from "./chat-quotes.js";
import { chatError, researchPlan, updateWebReview, webActivity } from "./chat-research.js";

const active = (run) => ["queued", "running"].includes(run?.status);
const route = (part) => encodeURIComponent(part);
const folderIcon = "M3 8V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v10a1 1 0 0 1-1 1H5a2 2 0 0 1-2-2V8z";

function lineIcon(pathData) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.classList.add("chat-icon");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", pathData);
  svg.append(path);
  return svg;
}

function assistantSpeaker() {
  return el("strong", {lang:"en"}, el("i", {class:"mark", "aria-hidden":"true"}), "Relay");
}

function copyMessageButton(message) {
  const label = t("Copy message", "העתקת הודעה");
  const icon = el("i", {class:"copy-icon", "aria-hidden":"true"});
  let feedback;
  const copy = el("button", {type:"button", class:"message-action copy-message", title:label, "aria-label":label,
    onclick:async () => {
      const parts = (message.replies ?? []).flatMap(({quote, comment}) => [quote, comment]);
      const content = [...parts, message.content].filter(Boolean).join("\n\n");
      try {
        if (await copyText(content, copy)) {
          clearTimeout(feedback);
          icon.className = "";
          icon.textContent = "✓";
          copy.setAttribute("aria-label", t("Copied", "הועתק"));
          feedback = setTimeout(() => {
            icon.textContent = "";
            icon.className = "copy-icon";
            copy.setAttribute("aria-label", label);
          }, 1800);
          return;
        }
      } catch { /* Clipboard access can be unavailable. */ }
      reportError(null, "Copy chat message failed");
      notify(t("Could not copy the message", "העתקת ההודעה נכשלה"));
    }}, icon);
  return copy;
}

function messageActions(message, memory) {
  const label = t("Message actions", "פעולות להודעה");
  const group = el("div", {class:"message-action-buttons", id:`message-actions-${message.id}`},
    copyMessageButton(message), memory);
  const toggle = el("button", {type:"button", class:"message-action message-actions-toggle",
    title:label, "aria-label":label, "aria-controls":group.id, "aria-expanded":false,
    onclick: () => {
      const opening = toggle.getAttribute("aria-expanded") === "false";
      const previous = toggle.closest(".transcript").querySelector('.message-actions-toggle[aria-expanded="true"]');
      previous?.setAttribute("aria-expanded", "false");
      toggle.setAttribute("aria-expanded", String(opening));
    }}, lineIcon("M4 12h.01M12 12h.01M20 12h.01"));
  return el("div", {class:"message-actions", onkeydown: event => {
    if (event.key !== "Escape" || toggle.getAttribute("aria-expanded") !== "true") return;
    event.stopPropagation();
    toggle.setAttribute("aria-expanded", "false");
    toggle.focus();
  }}, toggle, group);
}

async function readEvents(path, cursor, signal, receive, onFailure) {
  const url = `${path}/stream?after=${cursor}`;
  const context = requestContext(url, "GET");
  let stage = "Opening the event stream";
  let response;
  let reader;
  let pending = "";
  let data = [];
  try {
    response = await apiResponse(url, "GET", undefined, signal, {context});
    stage = "Reading the event stream body";
    reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    while (!signal.aborted) {
      stage = "Reading the event stream body";
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      let end;
      while ((end = pending.indexOf("\n")) !== -1) {
        const line = pending.slice(0, end).replace(/\r$/, "");
        pending = pending.slice(end + 1);
        if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
        if (!line && data.length) {
          stage = "Decoding an event as JSON";
          const event = JSON.parse(data.join("\n"));
          data = [];
          stage = "Applying a conversation event";
          await receive(event);
        }
      }
    }
  } catch (error) {
    onFailure(responseDiagnostics(context, response, stage));
    throw error;
  } finally {
    if (reader) {
      await reader.cancel().catch(() => {});
      reader.releaseLock();
    }
  }
}

const submitButton = (en, he) =>
  el("button", { type: "submit", class: "primary" }, t(en, he));
const empty = (en, he) => el("p", { class: "muted" }, t(en, he));

export function conversationsPage(
  view,
  { project, chooseProject, agents, saved, session, rail, historyRail = rail, titleSlot, closeDrawer, openSidebar, isSessionCurrent },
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
  const stage = view.closest(".stage");
  const viewport = window.visualViewport;
  function fitViewport() {
    // Some mobile browsers shrink only the visual viewport when the keyboard opens.
    // Pinch zoom stays under browser control.
    if (viewport.scale === 1 && viewport.height < window.innerHeight - 1) {
      stage.style.setProperty("--chat-visible-height", Math.floor(viewport.height) + "px");
    } else {
      stage.style.removeProperty("--chat-visible-height");
    }
  }
  if (viewport) {
    fitViewport();
    viewport.addEventListener("resize", fitViewport, {signal:page.signal});
  }
  const drafts = saved.drafts ??= new Map();
  const sending = saved.sending ??= new Map();
  const application = session.features?.application ? managedApplication(project, session.role === "admin", page.signal) : null;
  const environment = session.features?.development
    ? developmentEnvironment(project, session.role === "admin", page.signal) : null;
  const projectTools = el("details", { class: "chat-project-tools", hidden: true },
    el("summary", {}, t("Project tools", "כלי הפרויקט")), el("div", {}, environment, application));
  let turn;
  const base = "projects/" + route(project) + "/conversations";
  const read = (path, signal = page.signal) =>
    api(path, "GET", undefined, signal);
  const projects = el("div", { class: "chat-projects" });
  const projectName = el("bdi", {class:"chat-project-name", dir:"auto"});
  const projectMenu = el("details", { class:"chat-project-menu" },
    el("summary", {},
      lineIcon(folderIcon),
      el("span", {class:"chat-project-heading"}, t("Projects ", "פרויקטים "), projectName)), projects, projectTools);
  const list = el("div", { class: "conversation-list" });
  const filterLabel = t("Filter loaded chats", "סינון השיחות שנטענו");
  const filter = el("input", {class:"chat-history-filter", type:"search", dir:"auto",
    value:saved.historyFilter ?? "", placeholder:t("Search recent chats", "חיפוש בשיחות האחרונות"),
    "aria-label":filterLabel, "aria-keyshortcuts":"Control+K Meta+K", title:filterLabel});
  const historySearch = el("div", {class:"chat-history-search"},
    lineIcon("M15.5 15.5 21 21M18 11a7 7 0 1 1-14 0 7 7 0 0 1 14 0Z"), filter);
  const noMatches = el("p", {class:"chat-no-matches", hidden:true, role:"status"},
    t("No matches in loaded chats.", "לא נמצאו התאמות בשיחות שנטענו."));
  function filterChats() {
    saved.historyFilter = filter.value;
    const match = filter.value.trim().toLocaleLowerCase();
    let count = 0;
    for (const row of list.children) {
      row.hidden = !row.dataset.title.toLocaleLowerCase().includes(match);
      if (!row.hidden) count++;
    }
    noMatches.hidden = !match || count > 0;
  }
  filter.addEventListener("input", filterChats);
  filter.addEventListener("keydown", event => {
    if (event.isComposing || !["ArrowDown", "Enter"].includes(event.key)) return;
    const matches = list.querySelectorAll("button:not([hidden])");
    if (!matches.length) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      matches[0].focus();
    } else if (filter.value.trim() && matches.length === 1) {
      event.preventDefault();
      matches[0].click();
    }
  });
  const thread = el("section", { class: "chat-thread" });
  const newChat = button(t("New chat", "שיחה חדשה"), safe(() => {
    closeDrawer();
    return showConversation(null, true);
  }), "chat-new");
  newChat.prepend(lineIcon("M12 5v14M5 12h14"));
  newChat.disabled = true;
  view.classList.add("chat-view");
  view.append(thread);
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
  moreConversations.hidden = true;
  const history = el("section", { class: "chat-history", hidden: true },
    el("h2", {}, t("Chat history", "היסטוריית שיחות")), historySearch, list, noMatches, moreConversations);
  document.addEventListener("keydown", event => {
    if (history.hidden || event.defaultPrevented || event.isComposing || event.altKey || event.shiftKey ||
      !(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "k" || document.querySelector("dialog[open]")) return;
    event.preventDefault();
    openSidebar();
    historyRail.scrollTop = 0;
    filter.focus({preventScroll:true});
    filter.select();
  }, {signal:page.signal});
  rail.append(newChat, projectMenu);
  historyRail.append(history);

  async function loadProjects() {
    let pageItems = await read("projects");
    if (page.signal.aborted) return;
    let selectedProject = pageItems.find((item) => item.id === project);
    if (!selectedProject && pageItems.length === 100) {
      try {
        selectedProject = await api("projects/" + route(project), "GET", undefined, page.signal, {allowMissing:true});
      } catch (error) {
        if (error.status !== 404) throw error;
      }
      if (page.signal.aborted) return;
    }
    projectName.textContent = selectedProject?.title ?? project;
    projectName.title = projectName.textContent;
    const picker = el("div", {class:"chat-project-choices", role:"group",
      "aria-label":t("Saved projects", "פרויקטים שמורים")});
    const searchLabel = t("Filter loaded projects", "סינון הפרויקטים שנטענו");
    const search = el("input", {type:"search", dir:"auto", placeholder:searchLabel,
      "aria-label":searchLabel, oninput: () => renderProjectPicker()});
    const noMatches = el("p", {class:"chat-no-matches", role:"status", hidden:true},
      t("No matches in loaded projects.", "לא נמצאו פרויקטים תואמים ברשימה."));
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
      if (selectedProject) choices.delete(project);
      const ordered = selectedProject ? [selectedProject, ...choices.values()] : [...choices.values()];
      search.hidden = ordered.length <= 5 && after == null;
      const query = search.value.trim().toLocaleLowerCase();
      const matches = ordered.filter(item =>
        [item.title, item.id].some(value => value.toLocaleLowerCase().includes(query)));
      picker.replaceChildren(...matches.map(item => {
        const current = item.id === project;
        return el("button", {type:"button", class:"chat-project-choice", title:item.title,
          "data-project":item.id, "aria-current":current ? "true" : null,
          onclick: () => { if (!current) chooseProject(item.id); }},
          el("bdi", {dir:"auto"}, item.title),
          current ? lineIcon("m5 12 4 4L19 6") : null);
      }));
      noMatches.hidden = !query || matches.length > 0;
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
      search, picker, noMatches,
      actions(moreProjects),
      create,
    );
    projectTools.hidden = !selectedProject || !(application || environment);
    if (!selectedProject) projectMenu.open = true;
    if (selectedProject) await loadConversations();
    else
      thread.replaceChildren(
        el("div", {class:"project-setup"}, empty(
          "Save this project to start a conversation.",
          "יש לשמור את הפרויקט כדי להתחיל שיחה.",
        ), button(t("Set up project", "הגדרת פרויקט"), () => {
          projectMenu.open = create.open = true;
          openSidebar();
          title.focus();
        })),
      );
  }

  async function loadConversations() {
    const pageItems = await read(base);
    if (page.signal.aborted) return;
    items = pageItems;
    beforeConversation = items.length === 100 ? items.at(-1).id : null;
    newChat.disabled = false;
    await showConversation(saved.conversation ?? null);
  }

  function renderConversationList(id) {
    const choices = new Map(items.map((item) => [item.id, item]));
    if (
      saved.conversationRecord &&
      saved.conversationRecord.id === id &&
      !choices.has(id)
    )
      choices.set(id, saved.conversationRecord);
    saved.recents = historyEntries([...choices.values()], document.documentElement.lang);
    list.replaceChildren(
      ...saved.recents.map((item) =>
        el(
          "button",
          {
            type: "button",
            class: "item",
            "aria-pressed": item.id === id,
            "data-conversation": item.id,
            "data-title": item.title,
            title:item.title,
            onclick: safe(() => { closeDrawer(); return showConversation(item.id, true); }),
          },
          el("span", { dir: "auto" }, item.title),
          item.duplicateLabel ? el("time", {datetime:item.created_at}, item.duplicateLabel) : null,
        ),
      ),
    );
    moreConversations.hidden = beforeConversation == null;
    history.hidden = choices.size === 0;
    filterChats();
  }

  async function showConversation(id, focus = false) {
    turn?.abort();
    titleSlot?.replaceChildren();
    const request = new AbortController();
    turn = request;
    const visible = () => !page.signal.aborted && !request.signal.aborted;
    saved.conversation = id;
    renderConversationList(id);
    if (id || sending.has(id))
      thread.replaceChildren(empty("Loading conversation…", "השיחה נטענת…"));
    // A new view may mount while the previous view is still posting this draft.
    // Wait before reading its transcript or offering another submit button.
    if (sending.has(id)) {
      await sending.get(id).catch(() => {});
      if (!visible()) return;
      id = saved.conversation;
    }
    let url = id && base + "/" + route(id);
    let conversation = id ? await read(url, request.signal) : { messages: [], runs: [], next_cursor: null };
    if (!visible()) return;
    if (id) saved.conversationRecord = { id, title: conversation.title, created_at:conversation.created_at };
    renderConversationList(id);
    const runPanels = new Map();
    let pending = false;
    let conversationRequest = 0;
    let before = conversation.next_cursor;
    let olderMessages = [];
    let olderRuns = [];
    const messages = el("ol", {
      class: "transcript",
      "aria-label": t("Messages", "הודעות"),
    });
    document.addEventListener("click", event => {
      const expanded = messages.querySelector('.message-actions-toggle[aria-expanded="true"]');
      if (expanded && !expanded.parentElement.contains(event.target)) {
        expanded.setAttribute("aria-expanded", "false");
      }
    }, {signal:request.signal});
    const older = button(
      t("Older messages", "הודעות קודמות"),
      safe(async () => {
        older.disabled = true;
        try {
          const head = conversation.runs.at(-1)?.id;
          const history = await read(`${url}?before=${before}`, request.signal);
          if (!visible() || head !== conversation.runs.at(-1)?.id) return;
          const previousHeight = scroller.scrollHeight;
          const previousTop = scroller.scrollTop;
          olderMessages = [...history.messages, ...olderMessages];
          olderRuns = [...history.runs, ...olderRuns];
          before = history.next_cursor;
          renderConversation(false);
          scroller.scrollTop = previousTop + scroller.scrollHeight - previousHeight;
        } finally {
          older.disabled = false;
        }
      }),
    );
    const chooseProjectLabel = t("Switch project", "החלפת פרויקט");
    const projectDescription = projectName.textContent;
    const currentProject = el("button", {class:"chat-compose-project", type:"button",
      "aria-label":chooseProjectLabel, "aria-description":projectDescription,
      title:`${chooseProjectLabel} · ${projectDescription}`, onclick:() => {
        openSidebar();
        projectMenu.open = true;
        projectMenu.querySelector("summary").focus();
      }}, lineIcon(folderIcon), el("bdi", {dir:"auto"}, project === "default" ? t("Project", "פרויקט") : projectDescription));
    const welcome = el("header", { class: "chat-welcome" },
      el("h1", {}, t("How can I help?", "במה אפשר לעזור?")));
    const title = el("h1", { class: "chat-title", dir: "auto" }, conversation.title ?? "");
    if (saved.goalSeed && saved.goalSeed.id === id) {
      if (!conversation.messages.length && !drafts.has(id)) {
        drafts.set(id, { text: saved.goalSeed.prompt, mode: saved.goalSeed.mode, paths: "" });
      }
      delete saved.goalSeed;
    }
    const draftState = drafts.get(id) ?? { text: "", mode: "auto", paths: "" };
    const draft = el("textarea", {
      maxlength: 4000,
      required: true,
      dir: "auto",
      rows: 1,
      "aria-label": t("Message Relay", "הודעה ל־Relay"),
      placeholder: t("Ask a question or start a task", "כתבו שאלה או משימה"),
    });
    draft.value = draftState.text;
    const replies = draftState.replies ??= [];
    // Keep a lost-response check with the draft if the user visits another tool.
    function matchingMessage(receipt) {
      return conversation.messages.find(message => message.id > receipt.after &&
        message.role === "user" && message.content === receipt.prompt &&
        (message.replies?.length ?? 0) === receipt.submitted.length &&
        receipt.submitted.every((reply, index) => reply.quote === message.replies[index].quote &&
          reply.comment === message.replies[index].comment));
    }
    function clearSubmitted({typedText, originalReplies, submitted, resend}) {
      if (resend) return;
      if (draftState.text === typedText) draftState.text = "";
      originalReplies.forEach((reply, index) => {
        const position = replies.indexOf(reply);
        if (position >= 0 && reply.comment === submitted[index].comment) replies.splice(position, 1);
      });
      draft.value = draftState.text;
    }
    function saveDraft() {
      drafts.set(id, draftState);
      updateControls();
    }
    draft.addEventListener("input", () => {
      draftState.text = draft.value;
      saveDraft();
    });
    const replyEditor = replyCards(replies, draft, t, notify, saveDraft, request.signal, messages);
    const suggestions = [
      [t("Plan a task", "תכנון משימה"),
        t("Help me break this task into steps: ", "עזור לי לחלק את המשימה הבאה לשלבים: "),
        "M9 6h11M9 12h11M9 18h11M3 6l1 1 2-3M3 12l1 1 2-3M3 18l1 1 2-3"],
      [t("Summarize notes", "סיכום הערות"),
        t("Summarize these notes and list the next steps: ", "סכם את ההערות הבאות וציין מה כדאי לעשות בהמשך: "),
        "M5 3h10l4 4v14H5z M14 3v5h5 M8.5 12h7M8.5 16h5"],
      [t("Compare options", "השוואת אפשרויות"),
        t("Compare the benefits and tradeoffs of these options: ", "השווה בין האפשרויות הבאות ופרט את היתרונות והחסרונות של כל אחת: "),
        "M4 5h6v14H4z M14 5h6v14h-6z M6.5 9h1M16.5 9h1 M6.5 12h1M16.5 12h1"],
    ];
    const starters = el("div", {class:"chat-starters", role:"group",
      "aria-label":t("Conversation starters", "הצעות לפתיחת שיחה")},
      suggestions.map(([label, prompt, icon]) => el("button", {
        type:"button", onclick:() => {
          if (draft.value || pending) return;
          draft.value = prompt;
          draft.dispatchEvent(new Event("input"));
          draft.focus();
          draft.setSelectionRange(prompt.length, prompt.length);
        },
      }, lineIcon(icon), label)));
    const mode = el(
      "select",
      { "aria-label": t("Execution mode", "מצב ביצוע") },
      availableModes(session.features)
        .map(([value, label]) => el("option", { value }, label)),
    );
    if ([...mode.options].some(option => option.value === draftState.mode)) mode.value = draftState.mode;
    const strengthPolicy = session.execution_strength;
    const strength = strengthPolicy ? depthSlider(t, strengthPolicy,
      draftState.strength ?? conversation.runs.at(-1)?.strength) : null;
    const paths = el("textarea", { dir: "ltr", rows: 2 });
    paths.value = draftState.paths;
    paths.addEventListener("input", () => { draftState.paths = paths.value; drafts.set(id, draftState); });
    const repositoryOptions = el("div", { class: "stack chat-repository-options", hidden: mode.value !== "repository" },
      field(t("Permitted paths (optional, one per line)", "נתיבים מותרים (אופציונלי, נתיב בכל שורה)"), paths),
      el("small", { class: "muted" }, t(
        "Leave blank to use eligible existing modules. List up to 24 exact paths to restrict edits or permit a new file.",
        "אפשר להשאיר ריק כדי להשתמש במודולים המותרים הקיימים. ניתן לציין עד 24 נתיבים מדויקים להגבלת עריכות או להוספת קובץ.",
      )), projectInstructions(project, request.signal));
    const deliveryPaths = el("textarea", {dir:"ltr", rows:2});
    deliveryPaths.value = draftState.deliveryPaths ?? "";
    const deliveryField = field(t("Files to include in the local delivery diff (optional, one per line)",
      "קבצים להכללה בהשוואת המסירה המקומית (אופציונלי, נתיב בכל שורה)"), deliveryPaths);
    deliveryField.hidden = true;
    deliveryPaths.addEventListener("input", () => {
      draftState.deliveryPaths = deliveryPaths.value;
      drafts.set(id, draftState);
    });
    const experiment = el("input", {type:"checkbox"});
    const experimentField = field(t("Run a bounded local benchmark", "הרצת מדד ביצועים מקומי מוגבל"), experiment);
    experimentField.hidden = true;
    const picker = el("select", {dir:"ltr", "aria-label":t("Engineering skill", "מיומנות הנדסית")});
    const pickerHelp = el("small", {class:"muted", dir:"auto", role:"status"});
    const pickerPanel = el("div", {class:"stack chat-repository-options", hidden:mode.value !== "engineering_consult"},
      field(t("Engineering skill", "מיומנות הנדסית"), picker), pickerHelp, deliveryField, experimentField);
    let engineeringCatalog = [];
    function showSkillDescription() {
      deliveryField.hidden = picker.value !== "git-delivery";
      experimentField.hidden = picker.value !== "performance-engineering";
      if (experimentField.hidden) experiment.checked = false;
      pickerHelp.textContent = engineeringCatalog.find(item => item.slug === picker.value)?.description ?? "";
    }
    async function loadEngineeringCatalog() {
      if (mode.value !== "engineering_consult" || engineeringCatalog.length) return;
      pickerHelp.textContent = t("Loading skills…", "המיומנויות נטענות…");
      try {
        const catalog = await read("projects/" + route(project) + "/skills/engineering", request.signal);
        if (!visible()) return;
        engineeringCatalog = catalog.items;
        picker.replaceChildren(el("option", {value:"auto"}, t("Choose from my request", "בחירה לפי הבקשה שלי")),
          ...engineeringCatalog.map(item => el("option", {value:item.slug}, item.slug, " · v", String(item.version))));
        picker.value = engineeringCatalog.some(item => item.slug === draftState.engineeringSkill) ? draftState.engineeringSkill : "auto";
        showSkillDescription();
        if (!engineeringCatalog.length) {
          picker.replaceChildren();
          pickerHelp.textContent = t("No engineering skills available.", "אין מיומנויות הנדסיות זמינות.");
        }
      } catch (error) {
        if (visible()) pickerHelp.textContent = error.message;
      }
      if (visible()) updateControls();
    }
    picker.addEventListener("change", () => {
      draftState.engineeringSkill = picker.value;
      drafts.set(id, draftState);
      showSkillDescription();
      updateControls();
    });
    const optionsLabel = t("Chat options", "אפשרויות שיחה");
    const selection = el("span", {class:"chat-mode-label"});
    const optionsToggle = el("button", {type:"button", class:"chat-options-toggle",
      "aria-label":optionsLabel, title:optionsLabel, "aria-expanded":"false", "aria-controls":"chat-options"},
      lineIcon("M4 7h5m4 0h7M4 17h10m4 0h2M9 4v6m5 4v6"), selection);
    const options = el("div", {id:"chat-options", class:"chat-options-popover", hidden:true},
      strength?.element,
      el("details", {class:"chat-routing-options", open:mode.value !== "auto"},
        el("summary", {}, t("Choose a specific mode", "בחירת מצב ביצוע ידני")),
        field(t("Execution mode", "מצב ביצוע"), mode),
        el("p", {class:"muted"}, t("Automatic lets Relay choose how to handle each message.",
          "במצב אוטומטי Relay בוחר איך לטפל בכל הודעה."))));
    const optionsGroup = el("div", {class:"chat-options-group"}, optionsToggle, options);
    function setOptions(open, focusTarget) {
      options.hidden = !open;
      optionsToggle.setAttribute("aria-expanded", String(open));
      focusTarget?.focus({preventScroll:true});
    }
    optionsToggle.onclick = () => setOptions(options.hidden, options.hidden ? (strength?.control ?? options.querySelector("summary")) : optionsToggle);
    optionsGroup.addEventListener("keydown", event => {
      if (event.key === "Escape" && !options.hidden) {
        event.preventDefault();
        event.stopPropagation();
        setOptions(false, optionsToggle);
      }
    });
    document.addEventListener("pointerdown", event => {
      if (!options.hidden && !optionsGroup.contains(event.target)) setOptions(false);
    }, {signal:request.signal});
    optionsGroup.addEventListener("focusout", event => {
      if (event.relatedTarget && !optionsGroup.contains(event.relatedTarget)) setOptions(false);
    });
    function showMode() {
      const settings = [mode.value !== "auto" && mode.selectedOptions[0].textContent,
        strength && depthLabel(t, strength.value())].filter(Boolean);
      selection.textContent = [optionsLabel, ...settings].join(" · ");
      optionsToggle.setAttribute("aria-description", settings.join(" · "));
    }
    showMode();
    strength?.control.addEventListener("input", () => {
      draftState.strength = strength.value();
      drafts.set(id, draftState);
      showMode();
    });
    mode.addEventListener("change", () => {
      draftState.mode = mode.value;
      drafts.set(id, draftState);
      repositoryOptions.hidden = mode.value !== "repository";
      pickerPanel.hidden = mode.value !== "engineering_consult";
      void loadEngineeringCatalog();
      updateControls();
      showMode();
      setOptions(false, draft);
    });
    const sendLabel = t("Send message", "שליחת הודעה");
    const send = el("button", { type: "submit", class: "chat-send", "aria-label": sendLabel, title: sendLabel },
      lineIcon("M12 19V5m-6 6 6-6 6 6"));
    const sendingStatus = el("span", { class: "chat-sending", role: "status" });
    const stop = button(
      t("Stop run", "עצירת הרצה"),
      safe(() => action("cancel")),
      "danger",
    );
    const scroller = el("div", { class: "chat-scroll" },
      el("div", { class: "chat-column" }, titleSlot ? null : title, older, messages));
    selectionReply(scroller, request.signal, t, replyEditor.add, notify);
    const jumpLabel = t("Jump to latest message", "מעבר להודעה האחרונה");
    const jump = el("button", {type:"button", class:"jump-latest", hidden:true, "aria-label":jumpLabel,
      title:jumpLabel, onclick:() => {
        scroller.scrollTop = scroller.scrollHeight;
        jump.hidden = true;
        draft.focus({preventScroll:true});
      }}, lineIcon("M12 4v15m-6-6 6 6 6-6"));
    const nearLatest = () => scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
    scroller.addEventListener("scroll", () => {
      if (!jump.hidden && nearLatest()) jump.hidden = true;
    }, {passive:true});
    const errorText = el("span", {role:"alert"});
    let reloadNeeded = false;
    const retryLabel = t("Try again", "ניסיון חוזר");
    let failedSubmission = null;
    const retrySend = button(retryLabel, safe(async () => {
      // A lost receipt can be reconciled even while the accepted run is busy.
      if (!reloadNeeded && !(draftState.receipt && send.disabled)) {
        if (failedSubmission) await submitMessage(failedSubmission);
        else composer.requestSubmit();
        return;
      }
      await showConversation(id, true);
    }));
    function resolveDraft(useExisting) {
      if (useExisting) clearSubmitted(draftState.receipt);
      delete draftState.receipt;
      sendError.hidden = true;
      deliveryChoices.hidden = true;
      retrySend.hidden = false;
      replyEditor.render();
      updateControls();
      draft.focus({preventScroll:true});
    }
    const deliveryChoices = actions(
      button(t("Use existing message", "שימוש בהודעה הקיימת"), () => resolveDraft(true)),
      button(t("Keep editing draft", "המשך עריכת הטיוטה"), () => resolveDraft(false)),
    );
    deliveryChoices.hidden = true;
    const sendError = el("div", {class:"chat-send-error", hidden:true}, errorText, retrySend, deliveryChoices);
    function checkReceipt(receipt) {
      const match = matchingMessage(receipt);
      if (!match) {
        delete draftState.receipt;
        return false;
      }
      // Matching text can also come from another operator. Only the user can resolve this draft.
      errorText.textContent = t("A matching message is already in this chat. Your draft is saved.",
        "הודעה זהה כבר מופיעה בשיחה. הטיוטה שלך שמורה.");
      retrySend.hidden = true;
      deliveryChoices.hidden = false;
      sendError.hidden = false;
      return true;
    }
    const messageNodes = new Map();
    let lastMessageId = null;

    function renderConversation(follow = true) {
      const nearEnd = nearLatest();
      const latest = conversation.messages.at(-1)?.id ?? 0;
      const arrived = lastMessageId !== null && latest > lastMessageId;
      const allMessages = new Map(
        [...olderMessages, ...conversation.messages].map((message) => [
          message.id,
          message,
        ]),
      );
      const allRuns = new Map(
        [...olderRuns, ...conversation.runs].map((run) => [run.id, run]),
      );
      let position = 0;
      function place(node) {
        if (messages.children[position] !== node)
          messages.insertBefore(node, messages.children[position] ?? null);
        position++;
      }
      const answeredRuns = new Set(Array.from(allMessages.values()).filter(message => message.role === "assistant")
        .map(message => message.run_id));
      const placedRuns = new Set();
      function placePlan(runId) {
        const run = allRuns.get(runId);
        if (!run || placedRuns.has(runId)) return;
        if (!runPanels.has(runId)) runPanels.set(runId, createRunPanel(run));
        const panel = runPanels.get(runId);
        panel.updateActions();
        place(panel.node);
        if (panel.preview && !answeredRuns.has(runId)) place(panel.preview);
        placedRuns.add(runId);
      }
      const animate = lastMessageId !== null && follow && !matchMedia("(prefers-reduced-motion: reduce)").matches;
      for (const message of allMessages.values()) {
        let node = messageNodes.get(message.id);
        if (!node) {
          const assistant = message.role === "assistant";
          const preview = assistant && runPanels.get(message.run_id)?.finishAnswer();
          node = preview || el("li", {class:"message " + (assistant ? "assistant-message" : "user-message")});
          node.dataset.messageId = message.id;
          const speaker = assistant ? assistantSpeaker() : el("strong", {}, t("You", "אתם"));
          node.replaceChildren(speaker);
          if (assistant) {
            node.append(renderChatAnswer(message.content, allRuns.get(message.run_id)?.web_sources, t));
          } else {
            const bubble = el("div", {class:"user-message-bubble"});
            for (const {quote, comment} of message.replies ?? []) {
              bubble.append(el("div", {class:"message-reply"}, quotedPassage(quote, t),
                comment && el("div", {class:"message-quote-comment", dir:"auto"}, comment)));
            }
            if (message.content) bubble.append(el("div", {class:"message-text", dir:"auto"}, message.content));
            node.append(bubble);
          }
          const memory = session.features?.conversation_memory ? messageMemory(
            project, id, message, request.signal, lineIcon("M6 4h12v16l-6-4-6 4z"),
          ) : null;
          node.append(messageActions(message, memory));
          if (!preview && animate && message.id > lastMessageId) {
            node.classList.add("new-message");
            node.addEventListener("animationend", () => node.classList.remove("new-message"), {once:true});
          }
          messageNodes.set(message.id, node);
        }
        if (message.role === "assistant") placePlan(message.run_id);
        place(node);
        if (message.role === "user") placePlan(message.run_id);
      }
      for (const [messageId, node] of messageNodes) {
        if (!allMessages.has(messageId)) {
          node.remove();
          messageNodes.delete(messageId);
        }
      }
      for (const [runId, panel] of runPanels) {
        if (!placedRuns.has(runId)) {
          panel.dispose();
          runPanels.delete(runId);
        }
      }
      replyEditor.refreshMarks();
      lastMessageId = latest;
      older.hidden = before == null;
      const isFresh = !id && !allMessages.size && !conversation.runs.length;
      thread.classList.toggle("is-fresh", isFresh);
      welcome.hidden = !isFresh;
      starters.hidden = !isFresh;
      currentProject.hidden = !isFresh;
      scroller.hidden = isFresh;
      title.textContent = conversation.title ?? "";
      title.hidden = !id;
      if (titleSlot && id && title.parentNode !== titleSlot) titleSlot.replaceChildren(title);
      if (follow && nearEnd) scroller.scrollTop = scroller.scrollHeight;
      if (follow && arrived && !nearEnd) jump.hidden = false;
    }

    function updateControls() {
      const latest = conversation.runs.at(-1);
      const panel = runPanels.get(latest?.id);
      const busy = active(panel?.record ?? latest);
      const completeReplies = replies.length > 0 && replies.every(reply => reply.comment.trim());
      send.disabled = pending || busy || !deliveryChoices.hidden || (mode.value === "engineering_consult" && !picker.value) || (!draft.value.trim() && !completeReplies);
      retrySend.disabled = pending || (!reloadNeeded && !draftState.receipt && (failedSubmission ? busy : send.disabled));
      send.hidden = busy;
      mode.disabled = picker.disabled = pending || busy;
      optionsToggle.disabled = pending || busy;
      if (strength) strength.control.disabled = pending || busy;
      if (pending || busy) setOptions(false);
      starters.classList.toggle("has-input", Boolean(draft.value));
      starters.inert = Boolean(draft.value) || pending;
      stop.hidden = !busy;
      stop.disabled = pending;
      for (const rendered of runPanels.values()) rendered.updateActions();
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
      // A completed turn and a new submission can refresh the same conversation.
      // The refresh that first renders the new run also subscribes to its updates.
      const latest = updated.runs.at(-1);
      const newPanel = latest && !runPanels.has(latest.id);
      if (latest && latest.id !== conversation.runs.at(-1)?.id) {
        const retained = new Set(updated.runs.map(run => run.id));
        const removed = new Set([...olderRuns, ...conversation.runs]
          .filter(run => (runPanels.get(run.id)?.record.status === "failed" || run.status === "failed") &&
            !retained.has(run.id))
          .map(run => run.id));
        olderMessages = olderMessages.filter(message => !removed.has(message.run_id));
        olderRuns = olderRuns.filter(run => !removed.has(run.id));
      }
      conversation = updated;
      renderConversation();
      updateControls();
      if (newPanel) runPanels.get(latest.id)?.watch();
      return true;
    }

    async function action(name) {
      const runId = conversation.runs.at(-1)?.id;
      if (pending || !runId) return;
      pending = true;
      updateControls();
      try {
        const result = await api(`${url}/runs/${route(runId)}/${name}`, "POST");
        if (!visible()) return;
        await refreshConversation();
        if (visible() && conversation.runs.at(-1)?.id === runId) runPanels.get(runId)?.watch(result);
      } finally {
        pending = false;
        if (visible()) updateControls();
      }
    }

    async function postMessage(payload, receipt) {
      if (!id) {
        const words = Array.from(payload.prompt.trim().replace(/\s+/gu, " "));
        const title = words.length > 64 ? words.slice(0, 63).join("") + "…" : words.join("");
        const created = await api(base, "POST", { title });
        id = created.id;
        url = base + "/" + route(id);
        conversation.title = created.title;
        drafts.delete(null);
        drafts.set(id, draftState);
        sending.set(id, sending.get(null));
        if (saved.conversation == null) {
          saved.conversation = id;
          saved.conversationRecord = created;
        }
        items.unshift(created);
        if (!page.signal.aborted) renderConversationList(saved.conversation);
        // A second write must never be issued with a subsequently changed session.
        if (!isSessionCurrent()) return null;
      }
      draftState.receipt = receipt;
      drafts.set(id, draftState);
      return api(url + "/messages", "POST", payload, undefined, {
        diagnosticSelection:{mode:payload.mode, strength:payload.strength},
      });
    }

    async function submitMessage(resend = null) {
      if (pending || !deliveryChoices.hidden || active(runPanels.get(conversation.runs.at(-1)?.id)?.record)) return;
      if (!resend && send.disabled) return;
      const typedText = resend ? resend.message.content : draft.value;
      const prompt = typedText.trim() ? typedText : "";
      const originalReplies = resend ? [] : replies.slice();
      const submitted = (resend ? resend.message.replies ?? [] : replies).map(({quote, comment}) => ({quote, comment}));
      const total = submitted.reduce((n, reply) => n + Array.from(reply.quote).length + Array.from(reply.comment).length, 0);
      if (total > 16000)
        throw Error(t("Shorten the passages or replies to fit 16,000 characters.", "יש לקצר את הקטעים או התגובות לעד 16,000 תווים יחד."));
      const receipt = {resend:Boolean(resend), after:conversation.messages.at(-1)?.id ?? 0, typedText, prompt, originalReplies, submitted};
      let posted = false;
      const gitDelivery = mode.value === "engineering_consult" && picker.value === "git-delivery";
      const editablePaths = (gitDelivery ? deliveryPaths : paths).value.split("\n").map((path) => path.trim()).filter(Boolean);
      if (!resend && (gitDelivery || mode.value === "repository") && editablePaths.length > 24)
        throw Error(t("Choose up to 24 paths.", "אפשר לבחור עד 24 נתיבים."));
      failedSubmission = resend;
      pending = true;
      reloadNeeded = false;
      retrySend.textContent = retryLabel;
      sendError.hidden = true;
      sendingStatus.textContent = t("Sending…", "שולח…");
      updateControls();
      const originalId = id;
      // Research is selected through automatic routing on the message endpoint.
      const priorMode = resend?.run.strategy === "research" ? "auto" : resend?.run.strategy ?? resend?.run.mode;
      const selectedStrength = resend ? resend.run.strength : strength?.value();
      const payload = {
        prompt, mode: priorMode ?? mode.value,
        ...(!resend && mode.value === "engineering_consult" ? {engineering_skill:picker.value} : {}),
        ...(!resend && mode.value === "engineering_consult" && picker.value === "performance-engineering" && experiment.checked
          ? {performance_experiment:true} : {}),
        ...(selectedStrength ? {strength: selectedStrength} : {}),
        ...(submitted.length ? {replies:submitted} : {}),
        ...(!resend && (gitDelivery || mode.value === "repository") && editablePaths.length ? { editable_paths: editablePaths } : {}),
      };
      async function submit() {
        if (draftState.receipt) {
          // Reconnect first when both a POST response and the subsequent transcript read were lost.
          if (!await refreshConversation()) return null;
          if (checkReceipt(draftState.receipt)) {
            runPanels.get(conversation.runs.at(-1)?.id)?.watch();
            return null;
          }
        }
        if (resend && ["repository", "engineering_consult"].includes(payload.mode)) {
          const original = await read(url + "/runs/" + route(resend.run.id), request.signal);
          if (original.strategy === "engineering_consult") {
            payload.mode = "engineering_consult";
            payload.engineering_skill = original.plan.engineering_skill?.slug ?? "auto";
            if (payload.engineering_skill === "performance-engineering" && original.plan.performance_experiment)
              payload.performance_experiment = true;
            if (payload.engineering_skill === "git-delivery" && original.plan.delivery_paths)
              payload.editable_paths = original.plan.delivery_paths;
          }
          if (original.plan?.scope?.access === "inspect") payload.mode = "repository_inspect";
          if (payload.mode === "repository" && original.plan?.scope?.editable_paths) payload.editable_paths = original.plan.scope.editable_paths;
        }
        const result = await postMessage(payload, receipt);
        if (result) {
          failedSubmission = null;
          posted = true;
          clearSubmitted(receipt);
          delete draftState.receipt;
          if (visible()) replyEditor.render();
        }
        return result;
      }
      const submission = submit();
      sending.set(originalId, submission);
      try {
        const result = await submission;
        if (!visible() || !result) return;
        await refreshConversation();
      } catch (error) {
        if (error.status && error.status < 500 && draftState.receipt === receipt)
          delete draftState.receipt;
        if (!visible()) return;
        reloadNeeded = posted;
        errorText.textContent = posted ? t("Message sent. The conversation could not be refreshed.",
          "ההודעה נשלחה. לא ניתן היה לטעון את השיחה המעודכנת.") : error.message;
        if (posted) retrySend.textContent = t("Reload conversation", "טעינת השיחה מחדש");
        sendError.hidden = false;
        if (draftState.receipt === receipt) {
          try {
            if (!await refreshConversation()) return;
          } catch (readError) {
            if (!(readError instanceof TypeError) || !visible()) return;
            errorText.textContent = t("Connection interrupted. Checking whether the message arrived…",
              "החיבור נקטע. בודק אם ההודעה התקבלה…");
            await new Promise(resolve => setTimeout(resolve, 1000));
            if (!visible() || draftState.receipt !== receipt) return;
            try {
              if (!await refreshConversation()) return;
            } catch {
              if (visible()) errorText.textContent = t("Delivery is still unknown. Your draft is saved. Try again to check.",
                "עדיין לא ידוע אם ההודעה התקבלה. הטיוטה שמורה. אפשר לנסות שוב כדי לבדוק.");
              return;
            }
            errorText.textContent = t("The message was not found in the conversation. Your draft is ready to retry.",
              "ההודעה לא נמצאה בשיחה. הטיוטה מוכנה לשליחה חוזרת.");
          }
          if (!visible()) return;
          if (checkReceipt(receipt)) {
            runPanels.get(conversation.runs.at(-1)?.id)?.watch();
          }
        }
      } finally {
        if (sending.get(originalId) === submission) sending.delete(originalId);
        if (sending.get(id) === submission) sending.delete(id);
        sendingStatus.textContent = "";
        pending = false;
        if (visible()) updateControls();
      }
    }

    const composer = el(
      "form",
      {class: "form conversation-composer", onsubmit: safe(() => submitMessage())},
      replyEditor.list, draft,
      el("div", { class: "chat-compose-controls" },
        el("div", {class:"chat-compose-settings"}, currentProject, optionsGroup), sendingStatus, send, stop),
      session.features?.repository ? repositoryOptions : null, pickerPanel,
    );
    draft.addEventListener("keydown", event => {
      if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229 ||
          event.altKey || event.ctrlKey || event.metaKey) return;
      event.preventDefault();
      if (!send.disabled) composer.requestSubmit();
    });
    const liveRow = el("div", {class:"chat-live-row"});
    const dock = el("div", { class: "chat-dock" }, jump, liveRow, sendError, composer, starters);
    thread.replaceChildren(scroller, welcome, dock);
    if (draftState.receipt) checkReceipt(draftState.receipt);
    renderConversation();
    updateControls();
    void loadEngineeringCatalog();
    if (focus || (!id && document.activeElement === document.body)) draft.focus({ preventScroll: true });
    runPanels.get(conversation.runs.at(-1)?.id)?.watch();

    function createRunPanel(run) {
      const runId = run.id;
      const progress = el("span", { class: "run-status row", role: "status", "aria-atomic": "true" }, badge(run.status));
      const resume = button(
        t("Resume run", "המשך הרצה"),
        safe(() => action("resume")),
      );
      const plan = el("div", { class: "run-plan" });
      const candidatePanel = el("div", {});
      const reviewHint = el("span", { class: "chat-plan-review-hint", hidden: true });
      const planSummary = el("summary", {}, el("span", {}, t("Execution plan", "תוכנית ביצוע")), reviewHint);
      const runDetails = el("details", { class: "chat-run-details" }, planSummary, plan, candidatePanel);
      const streamIssue = el("div", { role: "status" });
      const runError = el("p", { class: "run-error", role: "status", hidden: true });
      const reviewNotice = button(t("Review candidate", "סקירת ההצעה"), () => {
        runDetails.open = true;
        runDetails.querySelector("summary").focus();
      }, "chat-review-notice");
      reviewNotice.hidden = true;
      const resend = button(t("Send again", "שליחה שוב"), safe(async () => {
        const message = [...olderMessages, ...conversation.messages].find(item => item.role === "user" && item.run_id === runId);
        if (message && runRecord.status === "failed") await submitMessage({message, run:runRecord});
      }));
      const runRow = el("div", {class:"chat-run-row"}, progress, resume, reviewNotice);
      const webReview = el("section", { hidden: true, "aria-label": t("Web research", "בדיקה באינטרנט") });
      const runPanel = el("li", { class: "chat-run", "data-run-id": run.id }, webReview, runRow, runDetails, runError, resend, streamIssue);
      let runRecord = run;
      let controller;
      let preview = null;
      let previewBody;
      let interrupted;
      let answerCursor = 0;
      let answerText = "";
      let paintFrame = 0;
      let finished = run.status === "completed";
      function paintAnswer() {
        paintFrame = 0;
        if (finished || request.signal.aborted || !answerText) return;
        const follow = nearLatest();
        const body = renderAnswer(answerText, t);
        if (!preview) {
          interrupted = el("small", {class:"muted", hidden:true}, t("Response interrupted", "התשובה נקטעה"));
          preview = el("li", {class:"message assistant-message", "data-streaming-answer":runId},
            assistantSpeaker(), body, interrupted);
          runPanel.after(preview);
        } else {
          previewBody.replaceWith(body);
        }
        previewBody = body;
        interrupted.hidden = active(runRecord) || runRecord.status === "completed";
        if (follow) scroller.scrollTop = scroller.scrollHeight;
        else jump.hidden = false;
      }
      function clearPreview() {
        cancelAnimationFrame(paintFrame);
        paintFrame = 0;
        answerText = "";
        previewBody = null;
        preview?.remove();
        preview = null;
      }
      function restoreAnswer(snapshot) {
        if (finished || !(snapshot.answer_cursor > answerCursor)) return;
        clearPreview();
        answerCursor = snapshot.answer_cursor;
        answerText = snapshot.partial_answer || "";
        if (answerText) paintFrame = requestAnimationFrame(paintAnswer);
      }
      restoreAnswer(run);
      let wasActive = active(run);
      const latest = () => conversation.runs.at(-1)?.id === runId;
      progress.classList.toggle("chat-plan-outcome", !wasActive);
      if (!wasActive) planSummary.insertBefore(progress, reviewHint);
      function updateActions() {
        resume.hidden = !latest() || !runRecord.resumable || active(runRecord);
        resume.disabled = pending;
        resend.hidden = runRecord.status !== "failed";
        const current = conversation.runs.at(-1);
        resend.disabled = pending || !deliveryChoices.hidden || active(runPanels.get(current?.id)?.record ?? current);
        runRow.hidden = progress.parentElement !== runRow && resume.hidden && reviewNotice.hidden;
      }
      runDetails.addEventListener("toggle", () => {
        if (runDetails.open && !controller) watchRun();
      });
      return {node: runPanel, dispose() {
        controller?.abort();
        clearPreview();
        runPanel.remove();
        progress.remove();
      }, get preview() { return preview; }, finishAnswer() {
        finished = true;
        cancelAnimationFrame(paintFrame);
        answerText = "";
        previewBody = null;
        const node = preview;
        preview = null;
        if (node) delete node.dataset.streamingAnswer;
        return node;
      }, get record() { return runRecord; }, watch: watchRun, updateActions};

      function watchRun(knownRun) {
        controller?.abort();
        controller = new AbortController();
        const signal = AbortSignal.any([controller.signal, request.signal, page.signal]);
        const attached = () => !signal.aborted;
        const path = url + "/runs/" + route(runId);
        plan.replaceChildren();
        candidatePanel.replaceChildren();
        let reviewKey = null;
        let lastWebActivity;
        streamIssue.replaceChildren();
        updateControls();
        const events = [];
        let cursor = 0;
        let initial = true;
        runDetails.addEventListener("toggle", () => {
          if (runDetails.open && runRecord && attached()) renderRun();
        }, {signal});

        function renderRun() {
          const executing = active(runRecord);
          restoreAnswer(runRecord);
          if (preview) interrupted.hidden = executing || runRecord.status === "completed";
          updateWebReview(webReview, runRecord, project, session.role === "admin", request.signal);
          if (executing !== wasActive) {
            if (!executing && runDetails.contains(document.activeElement)) planSummary.focus({preventScroll:true});
            runDetails.open = false;
            wasActive = executing;
          }
          progress.dataset.active = String(executing);
          if (executing && progress.parentElement !== liveRow) liveRow.prepend(progress);
          if (!executing && progress.parentElement !== planSummary) planSummary.insertBefore(progress, reviewHint);
          progress.classList.toggle("chat-plan-outcome", !executing);
          const review = runRecord.result?.verification;
          const hint = review && !executing ? verificationSummary(review) : "";
          if (reviewHint.textContent !== hint) reviewHint.textContent = hint;
          reviewHint.dataset.status = review?.status ?? "";
          reviewHint.hidden = !hint;
          reviewNotice.hidden = runRecord.status !== "completed" ||
            !(runRecord.result?.repository?.adoption?.candidate_id || runRecord.result?.application);
          const stage = executing ? currentStage(events) : null;
          const activity = executing && runRecord.plan?.approval?.status === "executing" ? lastWebActivity : null;
          const waiting = executing && runRecord.plan?.approval?.status === "pending";
          const summary = [runRecord.status, waiting, stage, activity?.stage, activity?.host].join("|");
          if (progress.dataset.summary !== summary) {
            progress.dataset.summary = summary;
            progress.replaceChildren(waiting ? t("Waiting for approval", "ממתין לאישור")
              : activity ? webActivity(activity) : badge(runRecord.status));
            if (stage && !activity && !waiting) progress.append(el("span", {}, stage));
          }
          if (latest() && runRecord.error?.code !== "research_search_unavailable")
            reportFailedRun("Conversation run failed", runRecord, path);
          runError.textContent = chatError(runRecord.error);
          runError.dir = "auto";
          runError.hidden = !runRecord.error?.message;
          if (latest()) updateControls();
          else updateActions();
          if (!runDetails.open) return;
          const openSections = new Set(Array.from(plan.querySelectorAll("details[open][data-plan-section]"),
            section => section.dataset.planSection));
          const focused = document.activeElement;
          const focusedSection = plan.contains(focused) && focused.matches("summary")
            ? focused.parentElement.dataset.planSection : null;
          const focusedLink = plan.contains(focused) && focused.matches("a[href]") ? focused.href : null;
          plan.replaceChildren(researchPlan(runRecord, strengthPolicy?.caps) ?? executionPlan(runRecord, events, agents, strengthPolicy?.caps));
          if (runRecord.mode === "repository" || runRecord.strategy === "repository") {
            const details = repositoryProgress(runRecord, events);
            if (details) plan.append(details);
            const candidate = runRecord.result?.repository?.adoption;
            if (candidate?.candidate_id && reviewKey !== candidate.candidate_id && runRecord.status === "completed") {
              reviewKey = candidate.candidate_id;
              candidatePanel.replaceChildren(repositoryReview(project, candidate, session.role === "admin", signal));
            }
          }
          const pins = new Map();
          const result = runRecord.result;
          for (const pin of [result?.engineering_skill, ...(result?.repository?.skills ?? []),
            ...(result?.context_pack?.skills ?? [])]) {
            if (pin?.digest) pins.set(pin.digest, pin);
          }
          for (const event of events) {
            const pin = event.kind === "skill.selected" ? event.detail :
              ["repository.skill", "engineering.skill"].includes(event.kind) ? event.detail.skill : null;
            if (pin?.digest) pins.set(pin.digest, pin);
          }
          if (pins.size) plan.append(el("section", {class:"plan-criteria"},
            el("h3", {}, t("Engineering skills used", "מיומנויות הנדסיות שהשתתפו")),
            el("ul", {}, [...pins.values()].map(pin => el("li", {dir:"ltr", title:pin.digest}, pin.slug, " · v", String(pin.version)))),
            result?.verification === "advisory" ? el("p", {class:"muted"}, result.simulated
              ? t("Simulated read-only advice", "ייעוץ מדומה בקריאה בלבד") : t("Read-only model advice", "ייעוץ מודל בקריאה בלבד")) : null,
            result?.observations && Object.keys(result.observations).length ? el("details", {"data-plan-section":"skill-observations"},
              el("summary", {}, t("Diagnostic evidence", "ממצאי אבחון")),
              el("pre", {class:"report", dir:"ltr"}, JSON.stringify(result.observations, null, 2))) : null));
          const delivery = result?.git_delivery;
          if (delivery) plan.append(el("section", {class:"plan-criteria"}, el("h3", {}, t("Local Git delivery", "מסירת Git מקומית")),
            el("p", {class:"code break", dir:"ltr"}, delivery.review.branch, " · ", delivery.review.head ?? t("Initial branch", "ענף חדש")),
            delivery.changes.map(change => el("details", {"data-plan-section":"git-diff-" + change.path},
              el("summary", {dir:"ltr"}, change.path),
              el("p", {class:"code break", dir:"ltr"}, delivery.review.digests[change.path]),
              el("pre", {class:"report", dir:"ltr"}, change.diff)))));
          const olderContext = runRecord.result?.compacted?.excerpts;
          if (olderContext > 0) plan.append(empty(
            `Earlier conversation excerpts carried forward · ${olderContext}`,
            `קטעים מוקדמים מהשיחה שנכללו בהקשר · ${olderContext}`,
          ));
          const sources = memorySources(runRecord.result?.memory);
          if (sources) plan.append(sources);
          const skill = runRecord.result?.skill;
          if (skill) plan.append(el("section",{class:"plan-criteria"},el("h3",{},t("Skill execution","ביצוע מיומנות")),
            el("p",{dir:"auto"},skill.slug," · ",t("Version","גרסה")," ",String(skill.version)," · ",
              skill.scope === "global" ? t("Global","כללי") : project),
            el("p",{},t("Model calls","קריאות למודל")," · ",String(runRecord.result.execution.model_calls)),
            el("p",{class:"code break",dir:"ltr"},skill.receipt_id),
            el("details",{"data-plan-section":"skill-steps"},el("summary",{},t("Step results","תוצאות השלבים")),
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
          for (const section of plan.querySelectorAll("details[data-plan-section]")) {
            if (openSections.has(section.dataset.planSection)) section.open = true;
            if (section.dataset.planSection === focusedSection)
              section.querySelector("summary").focus({ preventScroll: true });
          }
          if (focusedLink) Array.from(plan.querySelectorAll("a[href]"))
            .find(link => link.href === focusedLink)?.focus({ preventScroll: true });
        }

        async function watch() {
          let failures = 0;
          while (attached()) {
            let diagnostic = {...requestContext(path, "GET"), outcome:"Reading the run record"};
            try {
              if (initial) {
                const fetched = knownRun && (!active(knownRun) || active(runRecord))
                  ? knownRun : await read(path, signal);
                if (!attached()) return;
                runRecord = fetched;
                renderRun();
                initial = false;
              }
              await readEvents(path, cursor, signal, async (event) => {
                if (!attached() || event.id <= cursor) return;
                if ((event.kind === "run.planned" && !runRecord.plan) || event.kind === "run.replanned" ||
                    event.kind === "research.review") {
                  const planned = await read(path, signal);
                  if (!attached()) return;
                  runRecord = planned;
                }
                cursor = event.id;
                if (event.kind === "answer_delta" || event.kind === "answer_reset") {
                  if (!finished && event.id > answerCursor) {
                    answerCursor = event.id;
                    if (event.kind === "answer_reset") clearPreview();
                    else {
                      answerText += event.detail.text;
                      if (!paintFrame) paintFrame = requestAnimationFrame(paintAnswer);
                    }
                  }
                  return;
                }
                events.push(event);
                if (event.kind === "research.activity") lastWebActivity = event.detail;
                if (
                  event.kind === "run.status" &&
                  active(runRecord) &&
                  event.detail.status === "running"
                )
                  runRecord.status = "running";
                renderRun();
              }, observation => { diagnostic = observation; });
              if (!attached()) return;
              const fetched = await read(path, signal);
              if (!attached()) return;
              runRecord = fetched;
              streamIssue.replaceChildren();
              renderRun();
              if (!active(runRecord)) {
                if (latest()) {
                  diagnostic = {...requestContext(url, "GET"), outcome:"Refreshing the transcript after the run ended"};
                  await refreshConversation(signal);
                }
                return;
              }
              failures = 0;
            } catch (error) {
              if (!attached()) return;
              if (lastWebActivity) {
                lastWebActivity = null;
                renderRun();
              }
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
                reportError({name:error?.name}, "Reading conversation updates", {
                  ...diagnostic, facts:[
                    "Consecutive failures: " + failures,
                    "Live updates disconnected and an explicit reconnect is available",
                  ],
                });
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
  }

  projects.append(empty("Loading projects…", "הפרויקטים נטענים…"));
  safe(loadProjects)();
  return () => {
    page.abort();
    turn?.abort();
  };
}
