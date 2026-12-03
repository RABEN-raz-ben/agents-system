// The shell owns navigation and presentation preferences. Session and project data
// remain in the application controller and are discarded on sign-out.
import { button, el, field } from "./dom.js";
import { historyEntries } from "./chat-history.js";

const narrow = matchMedia("(max-width: 960px)");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
let collapsed = localStorage.getItem("relay-sidebar") === "collapsed";

const paths = {
  workspace: "M3 9l9-6 9 6v11h-6v-7H9v7H3z",
  tasks: "M5 3h14v18H5z M8 8h8 M8 12h8 M8 16h5",
  agents:
    "M3 19v-2c0-4 12-4 12 0v2 M6 7a3 3 0 1 0 6 0a3 3 0 1 0-6 0 M16 5c4 0 4 5 1 6 M18 14q3 0 3 5",
  skills: "m12 3 2.4 6.6 6.6 2.4-6.6 2.4L12 21l-2.4-6.6L3 12l6.6-2.4z",
  knowledge: "M3 5q5-2 9 1q4-3 9-1v14q-5-2-9 1q-4-3-9-1z M12 6v14",
  recipes: "M5 3h10l4 4v14H5z M14 3v5h5 M8 12h8 M8 16h6",
  automations: "M12 3a9 9 0 1 0 0 18a9 9 0 1 0 0-18 M12 6v6l4 2",
  integrations: "m8 7 9 9 M9 9l-4 4a4 4 0 0 0 6 6l4-4 M14 8l3-3 M18 12l3-3",
  research: "M10 3a7 7 0 1 0 0 14a7 7 0 1 0 0-14 M15 15l6 6",
  laboratory: "M9 3h6 M10 3v6L4 19q-1 2 1 2h14q2 0 1-2L14 9V3 M7 15h10",
  cluster: "M3 4h7v6H3z M14 4h7v6h-7z M8 15h8v5H8z M6.5 10v2h11v-2 M12 12v3",
  operations: "M2 12h5l3-7 4 14 3-7h5",
  compose:
    "M12 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-6 M16 4l4 4 M9 15l4-1 8-8-3-3-8 8z",
  sidebar: "M3 5h18v14H3z M9 5v14",
  tools: "M3 4h7v7H3z M14 4h7v7h-7z M3 15h7v5H3z M14 15h7v5h-7z",
  settings: "M4 7h6m5 0h5M4 17h11m4 0h1 M10 4v6 M15 14v6",
  chat: "M20 14a2 2 0 0 1-2 2H9l-5 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z",
  back: "M20 12H4m7-7-7 7 7 7",
  chevron: "m7 10 5 5 5-5",
  close: "m6 6 12 12 M18 6 6 18",
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  for (const [key, value] of Object.entries({
    viewBox: "0 0 24 24",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "1.65",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
    class: "shell-icon",
  }))
    svg.setAttribute(key, value);
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", paths[name]);
  svg.append(path);
  return svg;
}
export function brand() {
  return el(
    "span",
    { class: "brand", lang: "en" },
    el("i", { class: "mark", "aria-hidden": "true" }),
    el("span", { dir: "ltr" }, "Relay"),
  );
}

function workTools(t, titles, page, choose) {
  const label = t("Work tools", "כלי עבודה");
  const closeLabel = t("Close work tools", "סגירת כלי העבודה");
  const dialog = el("dialog", {
    id: "work-tools", class: "work-tools", closedby: "any", "aria-labelledby": "work-tools-title",
  });
  const close = el("button", {
    type: "button", class: "icon-button", autofocus: true,
    "aria-label": closeLabel, title: closeLabel, onclick: () => dialog.close(),
  }, icon("close"));
  const nav = el("nav", { id: "tool-nav", class: "tool-nav", "aria-labelledby": "work-tools-title" });
  const searchLabel = t("Find a tool", "חיפוש כלי");
  const noMatches = el("p", { class: "tools-no-matches", role: "status", hidden: true },
    t("No tools match this search.", "לא נמצאו כלים שמתאימים לחיפוש."));
  const search = el("input", {
    type: "search", dir: "auto", "aria-label": searchLabel, "aria-controls": nav.id,
    placeholder: searchLabel, oninput: filterTools,
    onkeydown: event => {
      if (event.isComposing || !["ArrowDown", "Enter"].includes(event.key)) return;
      const matches = nav.querySelectorAll(".work-tool-card:not([hidden])");
      if (!matches.length) return;
      if (event.key === "ArrowDown") {
        event.preventDefault();
        matches[0].focus();
      } else if (search.value.trim() && matches.length === 1) {
        event.preventDefault();
        matches[0].click();
      }
    },
  });
  const groups = [
    [t("Project work", "עבודה בפרויקט"), {
      workspace: t("Plan work and follow the project’s progress.", "תכנון העבודה ומעקב אחר התקדמות הפרויקט."),
      tools: t("Manage the project’s development environment and application.", "ניהול סביבת הפיתוח והיישום של הפרויקט."),
      tasks: t("Review tasks, results, and approvals.", "סקירת משימות, תוצאות ואישורים."),
      research: t("Review web research and its sources.", "סקירת מחקרי רשת והמקורות שלהם."),
      knowledge: t("Manage project documents and saved memories.", "ניהול מסמכים וזיכרונות ששמורים בפרויקט."),
    }],
    [t("Reusable tools", "כלים לשימוש חוזר"), {
      recipes: t("Save and reuse task templates.", "שמירה ושימוש חוזר בתבניות משימה."),
      automations: t("Schedule recurring workflows and review their runs.", "תזמון תהליכים חוזרים ומעקב אחר ההרצות שלהם."),
      skills: t("Browse the skills available to agents.", "עיון במיומנויות הזמינות לסוכנים."),
    }],
    [t("Management", "ניהול"), {
      agents: t("See agent roles, models, and tools.", "צפייה בתפקידים, במודלים ובכלים של הסוכנים."),
      integrations: t("Manage external services and connected providers.", "ניהול שירותים חיצוניים וספקים מחוברים."),
      laboratory: t("Run evaluations and inspect their results.", "הרצת הערכות ובדיקת התוצאות שלהן."),
      cluster: t("Manage connected workers, model inventory, and shared tasks.", "ניהול מחשבים מחוברים, מודלים ומשימות משותפות."),
      clusterPeer: t("Join a coordinator, view shared projects, and send work.", "הצטרפות למתאם, עיון בפרויקטים משותפים ושליחת משימות."),
      operations: t("Check service health and operational activity.", "בדיקת מצב השירות והפעילות התפעולית."),
    }],
  ];
  for (const [groupLabel, descriptions] of groups) {
    const cards = Object.entries(descriptions).filter(([id]) => titles[id]).map(([id, description]) => {
      const titleId = `work-tool-${id}-title`;
      const descriptionId = `work-tool-${id}-description`;
      return el("button", {
        type: "button", class: "work-tool-card", "aria-current": page === id ? "page" : null,
        "aria-labelledby": titleId, "aria-describedby": descriptionId,
        onclick: () => {
          dialog.close();
          if (page !== id) choose(id);
        },
      }, el("span", { class: "work-tool-icon" }, icon(id === "clusterPeer" ? "cluster" : id)),
      el("span", { class: "work-tool-text" },
        el("strong", { id: titleId }, titles[id]), el("span", { id: descriptionId }, description)));
    });
    if (cards.length) nav.append(el("section", { class: "tool-group" },
      el("h3", {}, groupLabel), el("div", { class: "work-tool-grid" }, cards)));
  }
  function filterTools() {
    const query = search.value.trim().toLocaleLowerCase();
    let visibleCount = 0;
    for (const group of nav.children) {
      const cards = [...group.querySelectorAll(".work-tool-card")];
      for (const card of cards) {
        card.hidden = !card.textContent.toLocaleLowerCase().includes(query);
        if (!card.hidden) visibleCount++;
      }
      group.hidden = cards.every(card => card.hidden);
    }
    noMatches.hidden = visibleCount > 0;
  }
  dialog.append(el("header", { class: "work-tools-head" },
    el("div", { class: "work-tools-title-row" },
      el("h2", { id: "work-tools-title" }, icon("tools"), label), close),
    el("div", { class: "work-tools-search" }, icon("research"), search)),
    nav, noMatches);

  const header = el("button", {
    type: "button", class: "tool-launch", "aria-label": label, "aria-haspopup": "dialog", "aria-controls": dialog.id,
    onclick: event => {
      search.value = "";
      filterTools();
      event.currentTarget.focus({ preventScroll: true });
      dialog.showModal();
      dialog.scrollTop = 0;
    },
  }, icon("tools"), el("span", {}, label));
  return { dialog, header };
}

export function createShell({
  t,
  titles,
  page,
  project,
  role,
  choose,
  chooseProject,
  returnToChat,
  loadProjectChoices,
  showProjectInput = true,
  languageButton,
  logout,
  view,
  recents,
}) {
  const lifetime = new AbortController();
  const rail = el("div", { class: "chat-rail" });
  const historyRail = el("div", { class: "rail-history" });
  const tools = workTools(t, titles, page, choose);

  const themeSelect = el(
    "select",
    {
      onchange: (event) => {
        localStorage.setItem("relay-theme", event.target.value);
        window.dispatchEvent(new Event("relay-theme-change"));
      },
    },
    [
      ["system", t("Device setting", "לפי המכשיר")],
      ["light", t("Light", "בהיר")],
      ["dark", t("Dark", "כהה")],
    ].map(([value, label]) => el("option", { value }, label)),
  );
  themeSelect.value = document.documentElement.dataset.themePreference;
  const settings = el(
    "section",
    { id: "settings-menu", class: "shell-settings", hidden: true },
    field(t("Appearance", "מראה"), themeSelect),
    languageButton(),
    el("span", { class: "role" }, t("Access", "הרשאה"), " · ", role),
    button(t("Sign out", "יציאה"), logout, "shell-sign-out"),
  );
  const settingsButton = el(
    "button",
    {
      type: "button",
      class: "rail-action settings-toggle",
      "aria-expanded": "false",
      "aria-controls": "settings-menu",
      onclick: () => {
        settings.hidden = !settings.hidden;
        settingsButton.setAttribute("aria-expanded", String(!settings.hidden));
      },
    },
    icon("settings"),
    t("Settings", "הגדרות"),
    icon("chevron"),
  );
  const sidebar = el("aside", {
    id: "relay-sidebar",
    class: "sidebar",
    "aria-label": t("Sidebar", "סרגל הצד"),
  });
  const chatLink =
    titles.conversations && page !== "conversations"
      ? el(
          "button",
          {
            type: "button",
            class: "rail-action",
            onclick: () => choose("conversations"),
          },
          icon("chat"),
          titles.conversations,
        )
      : null;
  if (chatLink) {
    const fresh = button(
      t("New chat", "שיחה חדשה"),
      () => choose("conversations", null),
      "chat-new",
    );
    fresh.prepend(icon("compose"));
    rail.append(fresh);
    if (recents.length) {
      const recentList = el("div", { class: "conversation-list" });
      for (const item of historyEntries(
        recents,
        document.documentElement.lang,
      ).slice(0, 8))
        recentList.append(
          el(
            "button",
            {
              type: "button",
              class: "item",
              onclick: () => choose("conversations", item.id),
            },
            el("span", { dir: "auto" }, item.title),
            item.duplicateLabel
              ? el(
                  "time",
                  { class: "history-date", datetime: item.created_at },
                  item.duplicateLabel,
                )
              : null,
          ),
        );
      historyRail.append(
        el(
          "section",
          { class: "chat-history rail-recents" },
          el("h2", {}, t("Chat history", "היסטוריית שיחות")),
          recentList,
        ),
      );
    }
  }
  const close = el(
    "button",
    {
      type: "button",
      class: "icon-button",
      "aria-label": t("Close sidebar", "סגירת סרגל הצד"),
      title: t("Close sidebar", "סגירת סרגל הצד"),
      onclick: () => setSidebar(false),
    },
    icon("sidebar"),
  );
  sidebar.append(
    el("div", { class: "rail-head" }, brand(), close),
    el("div", { class: "rail-body" }, rail, chatLink),
    historyRail,
    el("div", { class: "rail-bottom" }, settingsButton, settings),
  );
  const open = el(
    "button",
    {
      type: "button",
      class: "icon-button",
      "aria-label": t("Open sidebar", "פתיחת סרגל הצד"),
      title: t("Open sidebar", "פתיחת סרגל הצד"),
      "aria-controls": sidebar.id,
      onclick: () => setSidebar(true),
    },
    icon("sidebar"),
  );
  const titleSlot = el("div",{class:"chat-header-title"});
  const top = el(
    "header",
    { class: "top" },
    el(
      "div",
      { class: "top-start" },
      open,
      page !== "conversations" && titles.conversations
        ? el("button", { type: "button", class: "return-chat", onclick: returnToChat },
          icon("back"), t("Back to chat", "חזרה לשיחה"))
        : el(
        "span",
        { class: "top-location" },
        brand(),
        page === "conversations" ? el("span", { class: "top-fresh-location" },
          icon("chat"), t("New chat", "שיחה חדשה")) : null,
      ),
      page === "conversations" ? titleSlot : null,
    ),
  );
  if (page === "conversations") {
    top.append(
      el(
        "span",
        { class: "header-project", hidden: project === "default" },
        t("Project", "פרויקט"),
        " · ",
        el("bdi", { dir: "auto" }, project),
      ),
    );
  } else if (showProjectInput) {
    const apply = el("button", {type:"submit", class:"project-submit", hidden:true},
      t("Switch project", "מעבר לפרויקט"));
    const choices = el("datalist", {id:"project-options"});
    let requested = false;
    const input = el("input", {
      value: project,
      required: true,
      dir: "ltr",
      pattern: "[a-zA-Z0-9][a-zA-Z0-9_\\-]{0,47}",
      "aria-label": t("Project", "פרויקט"),
      list: loadProjectChoices ? choices.id : null,
      oninput: () => { apply.hidden = input.value === project; },
      onfocus: async () => {
        if (!loadProjectChoices || requested) return;
        requested = true;
        try {
          const records = await loadProjectChoices(lifetime.signal);
          if (!lifetime.signal.aborted) choices.replaceChildren(...records.map(record =>
            el("option", {value:record.id, label:record.title})));
        } catch {
          requested = false;
        }
      },
    });
    top.append(
      el("form", { class: "project", onsubmit: event => {
        event.preventDefault();
        if (input.value !== project) chooseProject(input.value);
      }}, el("label", {}, t("Project", "פרויקט"), input), choices, apply),
    );
  }
  top.append(tools.header);
  if (titles.conversations && page === "conversations") {
    const label = t("Start new chat", "פתיחת שיחה חדשה");
    top.append(
      el(
        "button",
        {
          type: "button",
          class: "icon-button mobile-new-chat",
          "aria-label": label,
          title: label,
          onclick: () => choose("conversations", null),
        },
        icon("compose"),
      ),
    );
  }
  const stage = el("div", { class: "stage" }, top, view);
  const overlay = el("div", {
    class: "sidebar-shade",
    hidden: true,
    "aria-hidden": "true",
    onclick: () => setSidebar(false),
  });
  const shell = el(
    "div",
    { class: "shell", "data-page": page },
    sidebar,
    overlay,
    stage,
    tools.dialog,
  );
  let drawer = false;
  let animations = [];
  function cancelMotion() {
    for (const animation of animations) animation.cancel();
    animations = [];
  }
  function update() {
    const mobile = narrow.matches;
    const visible = mobile ? drawer : !collapsed;
    sidebar.hidden = !visible;
    sidebar.inert = !visible;
    open.hidden = visible;
    open.setAttribute("aria-expanded", String(visible));
    shell.classList.toggle("rail-visible", visible);
    shell.classList.toggle("drawer-open", mobile && drawer);
    overlay.hidden = !mobile || !drawer;
    stage.inert = mobile && drawer;
    if (mobile && drawer) {
      sidebar.setAttribute("role", "dialog");
      sidebar.setAttribute("aria-modal", "true");
    } else {
      sidebar.removeAttribute("role");
      sidebar.removeAttribute("aria-modal");
    }
  }
  function setSidebar(visible) {
    cancelMotion();
    const mobile = narrow.matches;
    const width = sidebar.offsetWidth || (innerWidth <= 1000 ? 218 : 260);
    if (mobile) drawer = visible;
    else {
      collapsed = !visible;
      localStorage.setItem(
        "relay-sidebar",
        collapsed ? "collapsed" : "expanded",
      );
    }
    update();
    sidebar.inert = !visible;
    (visible ? close : open).focus({ preventScroll: true });
    if (!reducedMotion.matches) {
      const duration = visible ? 180 : 150;
      const timing = { duration, easing: "cubic-bezier(.2,.7,.25,1)" };
      const frames = (from, to) => (visible ? [from, to] : [to, from]);
      sidebar.hidden = false;
      const sign = document.documentElement.dir === "rtl" ? 1 : -1;
      animations.push(
        sidebar.animate(
          frames(
            {
              transform: "translateX(" + sign * (mobile ? 100 : 15) + "%)",
              opacity: mobile ? 0.8 : 0,
            },
            { transform: "translateX(0)", opacity: 1 },
          ),
          timing,
        ),
      );
      if (mobile) {
        overlay.hidden = false;
        animations.push(
          overlay.animate(frames({ opacity: 0 }, { opacity: 1 }), timing),
        );
      } else {
        animations.push(
          shell.animate(
            frames(
              { gridTemplateColumns: "0px minmax(0,1fr)" },
              { gridTemplateColumns: width + "px minmax(0,1fr)" },
            ),
            timing,
          ),
        );
      }
      animations[0].finished.then(update, () => {});
    }
  }
  function closeDrawer() {
    if (drawer && narrow.matches) setSidebar(false);
  }
  function resize() {
    cancelMotion();
    drawer = false;
    update();
  }
  function keys(event) {
    if (event.defaultPrevented || tools.dialog.open) return;
    if (event.key === "Escape") {
      if (drawer) closeDrawer();
      else if (!settings.hidden) {
        settingsButton.click();
        settingsButton.focus();
      }
    }
    if (event.key !== "Tab" || !drawer) return;
    const elements = Array.from(
      sidebar.querySelectorAll(
        "button:not(:disabled),input:not(:disabled),select:not(:disabled),summary,a[href]",
      ),
    ).filter((element) => element.getClientRects().length);
    const end = event.shiftKey ? elements[0] : elements.at(-1);
    if (document.activeElement === end) {
      event.preventDefault();
      (event.shiftKey ? elements.at(-1) : elements[0]).focus();
    }
  }
  narrow.addEventListener("change", resize);
  document.addEventListener("keydown", keys);
  update();
  return {
    shell,
    rail,
    titleSlot,
    historyRail,
    closeDrawer,
    openSidebar: () => {
      if (sidebar.hidden) setSidebar(true);
    },
    dispose() {
      lifetime.abort();
      if (tools.dialog.open) tools.dialog.close();
      cancelMotion();
      narrow.removeEventListener("change", resize);
      document.removeEventListener("keydown", keys);
    },
  };
}
