// The shell owns navigation and presentation preferences. Session and project data
// remain in the application controller and are discarded on sign-out.
import { button, el, field } from "./dom.js";
import { historyEntries } from "./chat-history.js";

const systemTheme = matchMedia("(prefers-color-scheme: dark)");
const narrow = matchMedia("(max-width: 960px)");
const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
const storedTheme = localStorage.getItem("relay-theme");
let theme = ["light", "dark"].includes(storedTheme) ? storedTheme : "system";
let collapsed = localStorage.getItem("relay-sidebar") === "collapsed";
let toolsOpen = false;

function applyTheme() {
  const resolved =
    theme === "system" ? (systemTheme.matches ? "dark" : "light") : theme;
  document.documentElement.dataset.theme = resolved;
  document.querySelector('meta[name="theme-color"]').content =
    resolved === "dark" ? "#202322" : "#ffffff";
}
applyTheme();
systemTheme.addEventListener("change", applyTheme);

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
  operations: "M2 12h5l3-7 4 14 3-7h5",
  compose:
    "M12 5H6a2 2 0 0 0-2 2v11a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-6 M16 4l4 4 M9 15l4-1 8-8-3-3-8 8z",
  sidebar: "M3 5h18v14H3z M9 5v14",
  tools: "M3 4h7v7H3z M14 4h7v7h-7z M3 15h7v5H3z M14 15h7v5h-7z",
  settings: "M4 7h6m5 0h5M4 17h11m4 0h1 M10 4v6 M15 14v6",
  chat: "M20 14a2 2 0 0 1-2 2H9l-5 4V6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2z",
  chevron: "m7 10 5 5 5-5",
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
    "Relay",
  );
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
  languageButton,
  logout,
  view,
  recents,
}) {
  const lifetime = new AbortController();
  const rail = el("div", { class: "chat-rail" });
  const historyRail = el("div", { class: "rail-history" });
  const tools = el("nav", {
    id: "tool-nav",
    class: "tool-nav",
    "aria-label": t("Sections", "אזורים"),
  });
  const sections = [
    [t("Project work", "עבודה בפרויקט"), ["workspace", "tools", "tasks", "research", "knowledge"]],
    [t("Reusable tools", "כלים לשימוש חוזר"), ["recipes", "automations", "skills"]],
    [t("Management", "ניהול"), ["agents", "integrations", "laboratory", "operations"]],
  ];
  for (const [name, ids] of sections) {
    const group = el("div", {class:"tool-group", role:"group", "aria-label":name});
    for (const id of ids.filter(id => titles[id])) {
      group.append(
        el(
          "button",
          {
            type: "button",
            "aria-current": page === id ? "page" : null,
            onclick: () => choose(id),
          },
          icon(id),
          titles[id],
        ),
      );
    }
    if (group.childElementCount) {
      group.prepend(el("span", {class:"tool-group-label", "aria-hidden":"true"}, name));
      tools.append(group);
    }
  }
  const toggleTools = el(
    "button",
    {
      type: "button",
      class: "rail-action",
      "aria-controls": "tool-nav",
      onclick: () => {
        toolsOpen = tools.hidden;
        showTools();
      },
    },
    icon("tools"),
    t("Work tools", "כלי עבודה"),
    icon("chevron"),
  );
  function showTools() {
    tools.hidden = !toolsOpen;
    toggleTools.setAttribute("aria-expanded", String(toolsOpen));
  }
  showTools();

  const themeSelect = el(
    "select",
    {
      onchange: (event) => {
        theme = event.target.value;
        localStorage.setItem("relay-theme", theme);
        applyTheme();
      },
    },
    [
      ["system", t("Device setting", "לפי המכשיר")],
      ["light", t("Light", "בהיר")],
      ["dark", t("Dark", "כהה")],
    ].map(([value, label]) => el("option", { value }, label)),
  );
  themeSelect.value = theme;
  const settings = el(
    "section",
    { id: "settings-menu", class: "shell-settings", hidden: true },
    field(t("Appearance", "מראה"), themeSelect),
    languageButton(),
    el("span", { class: "role" }, t("Access", "הרשאה"), " · ", role),
    button(t("Sign out", "יציאה"), logout),
  );
  const settingsButton = el(
    "button",
    {
      type: "button",
      class: "rail-action",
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
    el("div", { class: "rail-body" }, rail, chatLink, toggleTools, tools),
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
        ? button(t("Back to chat", "חזרה לשיחה"), returnToChat, "return-chat")
        : el(
        "span",
        { class: "top-location" },
        page === "conversations" ? "Relay" : t("Work tools", "כלי עבודה"),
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
  } else {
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
    if (event.defaultPrevented) return;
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
      cancelMotion();
      narrow.removeEventListener("change", resize);
      document.removeEventListener("keydown", keys);
    },
  };
}

export function resetNavigation() {
  toolsOpen = false;
}
